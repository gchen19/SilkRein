"""R3: tests for the steerable region-refinement MCP surface (refine_region).

The write counterpart to R0's read-only describe_schematic_region: it re-orients
in-region net labels + power glyphs to lower the honest legibility cost, gated so it
never regresses the floor, and writes the refined sheet back. Contract tests (not
exact magnitudes) so they survive cost-weight tuning."""
import json
import tempfile
from pathlib import Path

import pytest

from kicad_mcp import schematic_refine as SR
from kicad_mcp.schematic_inspect import score_schematic_report

_FX = Path(__file__).parent / "datasets" / "hand_authored_references"

#: The fixture for the two tests that need refine to actually MOVE something.
#:
#: SR-1596 (2026-09-20): this was ``bq25622_charger`` until the ship-frame LETHAL
#: floor moved that fixture's production pick from
#: ``{joint_power_annotation, port_labels}`` to ``{}``. The new sheet is not
#: crowded any more — measured on one tree, combo the only variable:
#:
#:     old pick  14 targets, 2 moves, before lex (1,1,8,12), honest cost 130.56
#:     new pick   9 targets, 0 moves, before lex (0,1,8,11), honest cost  36.79
#:
#: i.e. refine is handed a sheet with 3.5x less honest cost and one fewer LETHAL
#: and correctly reports nothing left to rotate. That is refine agreeing with the
#: selector, NOT the floor blocking a repair — ``refine_region`` is a post-hoc
#: tool over an emitted ``.kicad_sch`` and never consults the selector; only its
#: INPUT changed. Rendered and eyeballed:
#: renders/schematic/2026-09-20/1596-ci-red-adjudication/.
#:
#: So the fixture moves rather than the assertions: relaxing ``n_moves > 0``
#: would have left the only gate on refine doing work asserting nothing.
#: ``signal_bus_crossing``'s production emit still refines (5 targets, 2 moves,
#: cost 24.64 -> 6.95, lethal/HARD/SOFT all held) and is not a SR-1596 mover.
_CROWDED_FX = "signal_bus_crossing"


def _emit(name: str) -> Path:
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

    spec_path = _FX / name / "spec.json"
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    spec = json.loads(spec_path.read_text())
    res = run_on_spec(spec)
    out = Path(tempfile.mkdtemp()) / f"{name}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    return out


def test_refine_region_lowers_cost_and_holds_floor():
    """On a crowded emitted sheet, refining a region covering the drawn area
    strictly lowers the honest cost while holding lethal/HARD and not raising SOFT,
    and writes a sheet that re-scores consistently (round-trip integrity)."""
    sch = _emit(_CROWDED_FX)
    rep = SR.refine_region(str(sch), 80, 80, 230, 180, apply=True)

    assert rep["ok"] is True
    assert rep["targets_in_region"] > 0
    assert rep["n_moves"] > 0
    assert rep["after"]["lex"][0] <= rep["before"]["lex"][0]   # lethal held
    assert rep["after"]["lex"][1] <= rep["before"]["lex"][1]   # HARD held
    assert rep["after"]["lex"][2] <= rep["before"]["lex"][2]   # SOFT not risen
    assert rep["after"]["cost"] < rep["before"]["cost"]        # honest win
    assert rep["written"] == str(sch)

    # The written file is valid and re-scores to the reported after-lex (the dump
    # round-trips through build_pool_from_sch, i.e. connectivity/geometry intact).
    rescored = score_schematic_report(str(sch))
    assert rescored["ok"] is True
    assert rescored["lex"] == rep["after"]["lex"]


def test_refine_region_preview_does_not_write():
    """apply=False reports the would-be delta but leaves the file byte-identical."""
    sch = _emit("bq25622_charger")
    before_bytes = sch.read_bytes()
    rep = SR.refine_region(str(sch), 80, 80, 230, 180, apply=False)
    assert rep["ok"] is True
    assert rep["written"] is None
    assert sch.read_bytes() == before_bytes


def test_refine_region_empty_region_noops():
    """A region with no rotatable elements is a safe no-op (0 moves, 0 delta,
    nothing written)."""
    sch = _emit("bq25622_charger")
    before_bytes = sch.read_bytes()
    rep = SR.refine_region(str(sch), 5, 5, 15, 15, apply=True)  # far corner, empty
    assert rep["ok"] is True
    assert rep["targets_in_region"] == 0
    assert rep["n_moves"] == 0
    assert rep["delta_cost"] == 0.0
    assert rep["written"] is None
    assert sch.read_bytes() == before_bytes


def test_refine_region_missing_file():
    rep = SR.refine_region("/no/such/file.kicad_sch", 0, 0, 1, 1)
    assert rep["ok"] is False and "not found" in rep["error"]


def test_refine_region_fast_path_matches_slow(monkeypatch):
    """The incremental fast path must produce byte-identical output + identical
    moves/deltas to the slow dump-reparse fallback (the incremental score is exact,
    so the greedy makes identical decisions).

    The two paths are run on the SAME emitted bytes — emit once, byte-COPY — because
    ``run_on_spec`` is not hash-seed-deterministic across calls, so two independent
    emissions can differ; the invariant under test is fast≡slow on identical input."""
    # SR-1596: same fixture move as above — on the post-floor bq25622_charger both
    # paths made ZERO moves, so "fast == slow" held vacuously.
    src = _emit(_CROWDED_FX)
    sch_fast = src.with_name("fast.kicad_sch")
    sch_slow = src.with_name("slow.kicad_sch")
    sch_fast.write_bytes(src.read_bytes())
    sch_slow.write_bytes(src.read_bytes())
    assert sch_fast.read_bytes() == sch_slow.read_bytes()  # identical by construction

    rep_fast = SR.refine_region(str(sch_fast), 80, 80, 230, 180, apply=True)
    monkeypatch.setattr(SR, "_try_attach_obstacles", lambda *a, **k: False)
    rep_slow = SR.refine_region(str(sch_slow), 80, 80, 230, 180, apply=True)

    assert rep_fast["n_moves"] > 0, (
        "both paths made zero moves — fast==slow would hold vacuously; the "
        "fixture is no longer crowded enough to exercise the greedy (SR-1596)")
    assert rep_fast["moves"] == rep_slow["moves"]
    assert rep_fast["before"] == rep_slow["before"]
    assert rep_fast["after"] == rep_slow["after"]
    assert sch_fast.read_bytes() == sch_slow.read_bytes()


# --- #1167: which supply and ground symbols are turned, and where the name goes ----

_FONT = "(effects (font (size 1.27 1.27)))"
_R_LIB = (
    '(symbol "Device:R" (property "Reference" "R" (at 0 0 0) ' + _FONT + ') '
    '(symbol "R_0_1" (rectangle (start -1.016 -2.54) (end 1.016 2.54) '
    '(stroke (width 0) (type default)) (fill (type none)))) (symbol "R_1_1" '
    + "".join(f'(pin passive line (at 0 {y} {a}) (length 1.27) (name "~" {_FONT}) '
              f'(number "{n}" {_FONT}))' for n, y, a in ((1, 3.81, 270), (2, -3.81, 90)))
    + "))")
_X, _Y = 101.6, 76.2


def _uuid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


def _resistor(n: int, x: float, y: float, rot: int = 0) -> str:
    hidden = _FONT[:-1] + " (hide yes))"
    return (f'(symbol (lib_id "Device:R") (at {x} {y} {rot}) (unit 1) (uuid "{_uuid(n)}") '
            f'(property "Reference" "R{n}" (at {x} {y} 0) {hidden}) '
            f'(property "Value" "10k" (at {x} {y} 0) {hidden}))')


def _power(n: int, lib: str, net: str, x: float, y: float, rot: int = 0, **kw) -> str:
    from kicad_mcp.authoring.sch.power_symbols import emit_power_symbol
    return emit_power_symbol(lib, net, (x, y), rot, _uuid(n), "s", str(n), **kw)


def _small_sheet(path: Path, *items: str) -> Path:
    path.parent.mkdir(exist_ok=True)
    path.write_text(f'(kicad_sch (version 20250114) (generator "t") (uuid "{_uuid(999)}") '
                    f'(paper "A4") (lib_symbols {_R_LIB}) ' + "\n".join(items) + ")")
    return path


def _whole_sheet(sch: Path) -> dict:
    return SR.refine_region(str(sch), 0, 0, 297, 210)


def _names_drawn(sch: Path) -> list[tuple]:
    """``(symbol angle, drawn angle of the name, mm of the name along the glyph, mm across
    it)`` of each power symbol, read from the file."""
    from kicad_mcp import sexpr
    from kicad_mcp.authoring.sch.label_geometry import power_glyph_extent_unit
    from kicad_mcp.schematic_edit_model import Sheet, child, is_power, lib_id_of, rot_of, xy_of
    out = []
    for inst in Sheet.from_tree(sexpr.loads(sch.read_text())).instances():
        if not is_power(inst):
            continue
        value = next(c for c in inst if isinstance(c, list) and c[1:2] == ["Value"])
        rot, (ax, ay) = round(rot_of(inst)), xy_of(inst)
        x, y, *deg = (float(v) for v in child(value, "at")[1:])
        ux, uy = power_glyph_extent_unit(value[2], rot, lib_id=lib_id_of(inst))
        out.append((rot, (sum(deg) + rot) % 180, (x - ax) * ux + (y - ay) * uy,
                    abs((x - ax) * uy) + abs((y - ay) * ux)))
    return out


def test_a_free_ground_symbol_is_not_turned(tmp_path):
    """1.27 mm of clear paper under its tip: the 4 mm box of the model grazes the next
    part, which is cosmetic. The label that lies on a part is still turned."""
    sch = _small_sheet(
        tmp_path / "a.kicad_sch", _resistor(1, _X, _Y),
        _power(2, "power:GND", "GND", _X, _Y + 3.81),
        _resistor(3, _X, _Y + 3.81 + 2.54 + 1.27 + 1.016, 90), _resistor(4, _X + 27.94, _Y),
        f'(label "STRAY" (at {_X + 25.4} {_Y} 0) (effects (font (size 1.27 1.27)) '
        f'(justify left)) (uuid "{_uuid(5)}"))')
    rep = _whole_sheet(sch)
    assert rep["before"]["lex"][3], "nothing grazes the ground symbol: this shows nothing"
    assert [(m["kind"], m["name"]) for m in rep["moves"]] == [("label", "STRAY")]


@pytest.mark.parametrize("lying", [False, True])
@pytest.mark.parametrize("net,lib", [("+5V", "power:+5V"), ("+3V0_Display", "power:VCC")])
def test_a_turned_supply_symbol_takes_its_name_along(tmp_path, monkeypatch, net, lib, lying):
    """A supply arrow drawn over a part is turned off it. Its name goes to the end of the
    arrow and stays level, and the report is the score of the file that was written, on the
    fast and on the slow path."""
    from kicad_mcp.authoring.sch.text_layout import CHAR_WIDTH_RATIO
    seen = {}
    for way in ("fast", "slow"):
        block = [(_X, _Y + 3.81)] if lying else [
            (_X - 5.08, _Y - 1.27, 90), (_X + 5.08, _Y - 1.27, 90)]
        sch = _small_sheet(tmp_path / way / "a.kicad_sch", _power(1, lib, net, _X, _Y),
                           _resistor(2, _X, _Y - 2.54, 90),
                           *(_resistor(3 + i, *at) for i, at in enumerate(block)))
        if way == "slow":
            monkeypatch.setattr(SR, "_try_attach_obstacles", lambda *_a: False)
        rep = _whole_sheet(sch)
        assert [m["kind"] for m in rep["moves"]] == ["power_symbol"]
        assert rep["after"]["lex"][:3] < rep["before"]["lex"][:3]
        assert score_schematic_report(str(sch))["lex"] == rep["after"]["lex"]
        (rot, angle, along, across), = _names_drawn(sch)
        assert (rot % 180 == 90) is lying
        assert rot != 0
        half = (len(net) * CHAR_WIDTH_RATIO if lying else 1.0) * 1.27 / 2
        assert angle == 0, "the name is not level"
        assert along - half > 2.54, "the name lies on the arrow"
        assert across == pytest.approx(0, abs=1e-3)
        seen[way] = rep["moves"], rep["before"], rep["after"], sch.read_bytes()
    assert seen["fast"] == seen["slow"]


def test_a_preview_of_a_turn_leaves_the_name_where_it_was(tmp_path):
    sch = _small_sheet(tmp_path / "a.kicad_sch", _power(1, "power:+5V", "+5V", _X, _Y),
                       _resistor(2, _X, _Y - 2.54, 90))
    before = sch.read_bytes()
    assert SR.refine_region(str(sch), 0, 0, 297, 210, apply=False)["n_moves"] == 1
    assert sch.read_bytes() == before


def test_a_mirrored_supply_symbol_is_left_alone(tmp_path):
    """The box model does not know which way a mirrored symbol points."""
    glyph = _power(1, "power:+5V", "+5V", _X, _Y).replace("(unit 1)", "(mirror x) (unit 1)", 1)
    sch = _small_sheet(tmp_path / "a.kicad_sch", glyph, _resistor(2, _X, _Y - 2.54, 90))
    assert _whole_sheet(sch)["moves"] == []


# --- #1304: the eyeball lens is held as well --------------------------------------

def _label_at_a_part(path: Path) -> Path:
    """A label drawn up to a resistor that it just touches, its wire going to the right.
    Level, its text lies along that wire: HARD in the eyeball lens, nothing in the
    production lens."""
    return _small_sheet(
        path, _resistor(1, _X, _Y - 5.08, 90),
        f'(label "STRAY" (at {_X} {_Y} 90) (effects (font (size 1.27 1.27)) '
        f'(justify left)) (uuid "{_uuid(5)}"))',
        f'(wire (pts (xy {_X + 2.54} {_Y}) (xy {_X} {_Y})) (stroke (width 0) '
        f'(type default)) (uuid "{_uuid(6)}"))')


@pytest.mark.parametrize("way", ["fast", "slow"])
def test_a_turn_that_adds_an_eyeball_hard_is_refused(tmp_path, monkeypatch, way):
    sch = _label_at_a_part(tmp_path / "a.kicad_sch")
    before = score_schematic_report(str(sch), lens="eyeball")["lex"]
    if way == "slow":
        monkeypatch.setattr(SR, "_try_attach_obstacles", lambda *_a: False)
    with monkeypatch.context() as m:        # what the production lens alone would do
        m.setattr(SR._EyeballLens, "holds", lambda *_a: True)
        blind = SR.refine_region(str(sch), 0, 0, 297, 210,
                                 out_path=str(tmp_path / "b.kicad_sch"))
    assert [x["rotation"] for x in blind["moves"]] == ["90->0"]
    struck = score_schematic_report(blind["written"], lens="eyeball")
    assert struck["lex"][1] == before[1] + 1
    assert "label_struck_by_own_wire" in {v["kind"] for v in struck["violations"]["hard"]}

    content = sch.read_bytes()
    rep = _whole_sheet(sch)
    assert rep["moves"] == []
    assert sch.read_bytes() == content
    assert rep["before"]["eyeball_lex"] == rep["after"]["eyeball_lex"] == before


def test_the_next_best_turn_is_taken_and_no_tier_rises_again():
    """A turn the eyeball lens refuses does not end the search for that symbol. And a HARD
    that one turn took away is not given back by the next one."""
    tgt = {"kind": "label", "name": "N", "anchor": (0.0, 0.0)}
    other = {"kind": "label", "name": "M", "anchor": (1.0, 0.0)}
    rots, asked = {"N": 0.0, "M": 0.0}, []
    offers = {("N", 90.0): ((0, 1, 0, 0), 5.0), ("N", 180.0): ((0, 0, 0, 0), 6.0),
              ("M", 90.0): ((0, 1, 0, 0), 1.0)}

    def holds(t, rot):
        asked.append((t["name"], rot))
        return rot != 90.0

    lex, cost, moves = SR._greedy(
        [tgt, other], (0, 1, 0, 0), 10.0, cur_rot=lambda t: rots[t["name"]],
        evaluate=lambda t, rot: offers.get((t["name"], rot)),
        commit=lambda t, rot: rots.update({t["name"]: rot}), holds=holds, max_iters=1)
    assert asked == [("N", 90.0), ("N", 180.0)]
    assert (lex, cost, rots) == ((0, 0, 0, 0), 6.0, {"N": 180.0, "M": 0.0})
    assert [m["rotation"] for m in moves] == ["0->180"]


def test_a_sheet_the_eyeball_lens_cannot_score_is_not_changed(tmp_path, monkeypatch):
    sch = _label_at_a_part(tmp_path / "a.kicad_sch")
    before = sch.read_bytes()
    monkeypatch.setattr(SR, "score_schematic_report", lambda *_a, **_k: {"ok": False, "error": "x"})
    rep = _whole_sheet(sch)
    assert rep["ok"] is False and "eyeball" in rep["error"]
    assert sch.read_bytes() == before
