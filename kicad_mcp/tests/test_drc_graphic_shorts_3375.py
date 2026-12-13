"""SR-3375 — a short through a copper graphic that ``kicad-cli pcb drc`` cannot see.

kicad-cli 10.0.0 decides the net of every track, via and netted copper graphic
from the pads of the copper it is joined to. Copper whose net has no pad is
given the net of whatever it touches, so two differently-netted ``gr_poly`` that
abut, overlap or nest pass with nothing reported — and a board the
distributed-element emitter writes is exactly that: netted polygons, no
footprint (the 20 % bandpass of SR-3343 was a shorted filter with zero errors).

Held here:

* :mod:`silkroute.core.drc_graphic_shorts` finds every such contact from the file's
  own nets, naming the two items, the nets, the layer and the place;
* ``run_drc`` merges what KiCad did not report into its report as
  ``shorting_items`` errors, and does not double a contact KiCad already names
  (the same board with a pad on each net);
* KiCad's own silence, so a release that reports these is noticed;
* no tracked board in the repo gains an error.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import warnings
from pathlib import Path

import pytest
from silkroute.core import drc_graphic_shorts as gs
from silkroute.core import sexpr

REPO = Path(__file__).resolve().parent.parent.parent
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


# -- a minimal board ------------------------------------------------------------
class B:
    """Builds the items of a probe board; uuids count up from 1 in call order."""

    def __init__(self):
        self.n = 0

    def uu(self) -> str:
        self.n += 1
        return f"00000000-0000-0000-0000-{self.n:012d}"

    @staticmethod
    def _net(n: int) -> str:
        return f"(net {n})" if n else ""

    def poly(self, n, x0, y0, x1, y1, layer="F.Cu"):
        return (f'\t(gr_poly (pts (xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1})) '
                f'(stroke (width 0) (type solid)) (fill yes) (layer "{layer}") {self._net(n)} '
                f'(uuid "{self.uu()}"))')

    def rect(self, n, x0, y0, x1, y1):
        return (f'\t(gr_rect (start {x0} {y0}) (end {x1} {y1}) (stroke (width 0) (type solid)) '
                f'(fill yes) (layer "F.Cu") {self._net(n)} (uuid "{self.uu()}"))')

    def circle(self, n, cx, cy, r):
        return (f'\t(gr_circle (center {cx} {cy}) (end {cx + r} {cy}) '
                f'(stroke (width 0) (type solid)) (fill yes) (layer "F.Cu") {self._net(n)} '
                f'(uuid "{self.uu()}"))')

    def line(self, n, x0, y0, x1, y1, w):
        return (f'\t(gr_line (start {x0} {y0}) (end {x1} {y1}) (stroke (width {w}) (type solid)) '
                f'(layer "F.Cu") {self._net(n)} (uuid "{self.uu()}"))')

    def seg(self, n, x0, y0, x1, y1, w, layer="F.Cu"):
        return (f'\t(segment (start {x0} {y0}) (end {x1} {y1}) (width {w}) (layer "{layer}") '
                f'(net {n}) (uuid "{self.uu()}"))')

    def via(self, n, x, y):
        return (f'\t(via (at {x} {y}) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net {n}) '
                f'(uuid "{self.uu()}"))')

    def fp(self, x, y, body, ref="U1", extra="", rot=0):
        return (f'\t(footprint "probe:fp" (layer "F.Cu") (uuid "{self.uu()}") (at {x} {y} {rot})\n'
                f'\t\t(property "Reference" "{ref}" (at 0 -3 0) (layer "F.SilkS") '
                f'(uuid "{self.uu()}") (effects (font (size 1 1) (thickness 0.15))))\n'
                f'\t\t(attr smd){extra}\n{body}\n\t)')

    def smd(self, n, px, py, w, h, num="1"):
        name = {1: "A", 2: "B"}[n]
        return (f'\t\t(pad "{num}" smd rect (at {px} {py}) (size {w} {h}) '
                f'(layers "F.Cu" "F.Mask") (net {n} "{name}") (uuid "{self.uu()}"))')

    def tht(self, n, px, py, d, drill):
        name = {1: "A", 2: "B"}[n]
        return (f'\t\t(pad "1" thru_hole circle (at {px} {py}) (size {d} {d}) (drill {drill}) '
                f'(layers "*.Cu" "*.Mask") (net {n} "{name}") (uuid "{self.uu()}"))')

    def fp_poly(self, x0, y0, x1, y1):
        return (f'\t\t(fp_poly (pts (xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1})) '
                f'(stroke (width 0) (type solid)) (fill yes) (layer "F.Cu") (uuid "{self.uu()}"))')

    def board(self, items) -> str:
        edges = [f'\t(gr_line (start {a} {b}) (end {c} {d}) (stroke (width 0.1) (type solid)) '
                 f'(layer "Edge.Cuts") (uuid "{self.uu()}"))'
                 for a, b, c, d in ((0, 0, 40, 0), (40, 0, 40, 30), (40, 30, 0, 30), (0, 30, 0, 0))]
        return "\n".join([
            "(kicad_pcb", "\t(version 20241229)", '\t(generator "probe_3375")',
            "\t(general (thickness 1.6))", '\t(paper "A4")', "\t(layers",
            '\t\t(0 "F.Cu" signal)', '\t\t(2 "B.Cu" signal)', '\t\t(5 "F.SilkS" user)',
            '\t\t(1 "F.Mask" user)', '\t\t(3 "B.Mask" user)', '\t\t(25 "Edge.Cuts" user)', "\t)",
            '\t(net 0 "")', '\t(net 1 "A")', '\t(net 2 "B")', *items, *edges, ")"]) + "\n"


def _a(b: B) -> str:                     # the subject: net A, x 5..15, y 5..8
    return b.poly(1, 5, 5, 15, 8)


def _a_big(b: B) -> str:                 # net A, x 5..25, y 5..15
    return b.poly(1, 5, 5, 25, 15)


def _silent_pairs() -> dict[str, tuple[str, str, tuple[float, float]]]:
    """``{name: (board text, the other item's description, the contact place)}`` —
    every pair kicad-cli 10.0.0 passes with no error while neither net has a pad
    (pads: while the polygon's net has none). The subject is ``Polygon [A]``."""
    out: dict[str, tuple[str, str, tuple[float, float]]] = {}

    def add(name, make, other, at):
        b = B()
        out[name] = (b.board(make(b)), other, at)

    add("gr_poly_touch", lambda b: [_a(b), b.poly(2, 6, 8, 14, 11)],
        "Polygon [B] on F.Cu", (6.0, 8.0))
    add("gr_poly_corner_touch", lambda b: [_a(b), b.poly(2, 15, 8, 25, 11)],
        "Polygon [B] on F.Cu", (15.0, 8.0))
    add("gr_poly_overlap", lambda b: [_a(b), b.poly(2, 6, 7.9, 14, 10.9)],
        "Polygon [B] on F.Cu", (14.0, 8.0))
    add("gr_poly_inside", lambda b: [_a_big(b), b.poly(2, 8, 8, 12, 12)],
        "Polygon [B] on F.Cu", (8.0, 8.0))
    add("gr_rect_touch", lambda b: [_a(b), b.rect(2, 6, 8, 14, 11)],
        "Rectangle [B] on F.Cu", (6.0, 8.0))
    add("gr_rect_inside", lambda b: [_a_big(b), b.rect(2, 8, 8, 12, 12)],
        "Rectangle [B] on F.Cu", (8.0, 8.0))
    add("gr_circle_overlap", lambda b: [_a(b), b.circle(2, 10, 9.4, 1.5)],
        "Circle [B] on F.Cu", (10.0, 8.0))
    add("gr_circle_inside", lambda b: [_a_big(b), b.circle(2, 10, 10, 1.5)],
        "Circle [B] on F.Cu", (10.0, 10.0))
    add("gr_line_overlap", lambda b: [_a(b), b.line(2, 6, 8.4, 14, 8.4, 1.0)],
        "Line [B] on F.Cu", (6.0, 8.0))
    add("gr_line_inside", lambda b: [_a_big(b), b.line(2, 8, 10, 12, 10, 1.0)],
        "Line [B] on F.Cu", (8.0, 10.0))
    add("track_overlap", lambda b: [_a(b), b.seg(2, 6, 8.4, 14, 8.4, 1.0)],
        "Track [B] on F.Cu", (6.0, 8.0))
    add("track_inside", lambda b: [_a_big(b), b.seg(2, 8, 10, 12, 10, 1.0)],
        "Track [B] on F.Cu", (8.0, 10.0))
    add("via_overlap", lambda b: [_a(b), b.via(2, 10, 8.3)],
        "Via [B] on F.Cu - B.Cu", (10.0, 8.0))
    add("via_inside", lambda b: [_a_big(b), b.via(2, 10, 10)],
        "Via [B] on F.Cu - B.Cu", (10.0, 10.0))
    add("smd_pad_touch", lambda b: [_a(b), b.fp(10, 9, b.smd(2, 0, 0, 4, 2))],
        "Pad 1 [B] of U1 on F.Cu", (8.0, 8.0))
    add("smd_pad_overlap", lambda b: [_a(b), b.fp(10, 8.9, b.smd(2, 0, 0, 4, 2))],
        "Pad 1 [B] of U1 on F.Cu", (12.0, 8.0))
    add("smd_pad_inside", lambda b: [_a_big(b), b.fp(10, 10, b.smd(2, 0, 0, 4, 2))],
        "Pad 1 [B] of U1 on F.Cu", (8.0, 9.0))
    add("tht_pad_overlap", lambda b: [_a(b), b.fp(10, 8.9, b.tht(2, 0, 0, 2, 1))],
        "Pad 1 [B] of U1 on F.Cu", (10.0, 8.0))
    add("tht_pad_inside", lambda b: [_a_big(b), b.fp(10, 10, b.tht(2, 0, 0, 2, 1))],
        "Pad 1 [B] of U1 on F.Cu", (10.0, 10.0))
    return out


SILENT = _silent_pairs()


def _find(tmp_path: Path, text: str, name: str = "b") -> dict:
    p = tmp_path / f"{name}.kicad_pcb"
    p.write_text(text)
    return gs.find_graphic_shorts(p)


# -- the check itself (no kicad-cli) --------------------------------------------
@pytest.mark.parametrize("name", sorted(SILENT))
def test_every_silent_pair_is_reported_with_items_nets_layer_and_place(tmp_path, name):
    text, other, at = SILENT[name]
    res = _find(tmp_path, text)
    assert res["checked"] is True
    assert len(res["violations"]) == 1, res
    v = res["violations"][0]
    assert v["type"] == "shorting_items" and v["severity"] == "error"
    assert v["description"] == "Items shorting two nets (nets A and B)"
    assert [i["description"] for i in v["items"]] == ["Polygon [A] on F.Cu", other]
    assert v["items"][0]["uuid"] == "00000000-0000-0000-0000-000000000001"
    assert all(i["uuid"] for i in v["items"])
    short = v["silkroute_short"]
    assert short["layer"] == "F.Cu" and short["nets"] == ["A", "B"]
    assert short["at"]["x"] == pytest.approx(at[0], rel=1e-12, abs=1e-12)
    assert short["at"]["y"] == pytest.approx(at[1], rel=1e-12, abs=1e-12)
    assert v["silkroute_note"] == gs.NOTE


def test_a_filled_circle_touching_tangentially_is_a_contact(tmp_path):
    """A circle is kept exact: flattened to chords it would stop 1 um short."""
    b = B()
    res = _find(tmp_path, b.board([_a(b), b.circle(2, 10, 9.5, 1.5)]))
    assert len(res["violations"]) == 1
    assert res["violations"][0]["silkroute_short"]["at"]["y"] == pytest.approx(8.0, rel=1e-12)


@pytest.mark.parametrize("gap_mm, shorts", [(0.0, 1), (-1e-6, 1), (1e-6, 0), (0.001, 0), (1.0, 0)])
def test_contact_is_zero_gap_or_overlap_and_one_nanometre_is_not(tmp_path, gap_mm, shorts):
    """KiCad reports a 1 nm gap as ``clearance`` by itself; 0 it does not."""
    b = B()
    res = _find(tmp_path, b.board([b.poly(1, 5, 5, 15, 8),
                                   b.poly(2, round(15 + gap_mm, 6), 5, 25, 8)]))
    assert len(res["violations"]) == shorts


def test_same_net_copper_may_touch(tmp_path):
    b = B()
    res = _find(tmp_path, b.board([_a(b), b.poly(1, 6, 8, 14, 11), b.seg(1, 6, 6, 20, 6, 1.0),
                                   b.fp(10, 6, b.smd(1, 0, 0, 1, 1))]))
    assert res["copper_graphics"] == 2 and res["violations"] == []


def test_contact_needs_a_shared_layer(tmp_path):
    b = B()
    res = _find(tmp_path, b.board([_a(b), b.poly(2, 6, 6, 14, 11, layer="B.Cu"),
                                   b.seg(2, 6, 6, 14, 6, 1.0, layer="B.Cu")]))
    assert res["copper_graphics"] == 2 and res["violations"] == []


def test_a_no_net_graphic_is_a_short_only_when_it_joins_two_nets(tmp_path):
    b = B()
    one = _find(tmp_path, b.board([_a(b), b.poly(0, 6, 8, 14, 11)]), "one")
    assert one["copper_graphics"] == 2 and one["netted_graphics"] == 1
    assert one["violations"] == []
    b = B()
    two = _find(tmp_path, b.board([_a(b), b.poly(2, 5, 12, 15, 15),
                                   b.poly(0, 8, 7.5, 12, 12.5)]), "two")
    assert len(two["violations"]) == 1
    v = two["violations"][0]
    assert [i["description"] for i in v["items"]] == [
        "Polygon [<no net>] on F.Cu", "Polygon [A] on F.Cu", "Polygon [B] on F.Cu"]
    assert v["silkroute_short"]["nets"] == ["A", "B"]


def test_net_tie_pads_tie_their_nets(tmp_path):
    """KiCad's own marker: the pads of one ``net_tie_pad_groups`` group may be joined
    by copper, so a polygon of one tied net on the pad of the other is no short."""
    def text(extra):
        b = B()
        pads = b.smd(1, -3, 0, 1, 1, "1") + "\n" + b.smd(2, 3, 0, 1, 1, "2")
        return b.board([b.poly(1, 6, 9.7, 13.2, 10.3), b.fp(10, 10, pads, extra=extra)])
    plain = _find(tmp_path, text(""), "plain")
    assert [i["description"] for i in plain["violations"][0]["items"]] == [
        "Polygon [A] on F.Cu", "Pad 2 [B] of U1 on F.Cu"]
    tied = _find(tmp_path, text('\n\t\t(net_tie_pad_groups "1, 2")'), "tied")
    assert tied["violations"] == [] and tied["tied_nets"] == [["A", "B"]]


def test_a_rotated_footprints_pad_is_placed_like_kicad_places_it(tmp_path):
    """Pad (at 3 0) in a footprint at 90 degrees sits at (x, y - 3): KiCad's y is down."""
    b = B()
    hit = _find(tmp_path, b.board([_a(b), b.fp(10, 11.4, b.smd(2, 3, 0, 1, 1), rot=90)]), "hit")
    assert len(hit["violations"]) == 1
    b = B()
    miss = _find(tmp_path, b.board([_a(b), b.fp(10, 11.4, b.smd(2, 3, 0, 1, 1), rot=270)]), "miss")
    assert miss["violations"] == []


def test_a_board_with_no_copper_graphic_is_not_parsed(tmp_path, monkeypatch):
    """The cost is proportional to copper graphics: zero of them, zero parse. A pad
    primitive is spelled ``gr_poly`` too and has no layer; the outline is no copper."""
    b = B()
    custom = ('\t\t(pad "1" smd custom (at 0 0) (size 1 1) (layers "F.Cu") (net 2 "B") '
              '(options (clearance outline) (anchor rect)) (primitives (gr_poly (pts (xy 0 0) '
              f'(xy 2 0) (xy 2 2)) (width 0) (fill yes))) (uuid "{b.uu()}"))')
    text = b.board([b.seg(1, 5, 6, 15, 6, 1.0), b.fp(10, 10, custom)])
    assert "(gr_poly" in text and "(gr_line" in text
    assert gs.has_copper_graphics(text) is False

    def boom(_text):
        pytest.fail("parsed a board that has no copper graphic")
    monkeypatch.setattr(sexpr, "loads", boom)
    res = _find(tmp_path, text)
    assert res == {"checked": True, "copper_graphics": 0, "netted_graphics": 0,
                   "footprint_graphics": 0,
                   "violations": [], "not_checked": {}, "tied_nets": [],
                   "elapsed_s": res["elapsed_s"]}


def test_what_is_not_checked_is_counted(tmp_path):
    b = B()
    text = b.board([_a(b), b.fp(10, 20, b.smd(2, 0, 3, 4, 1) + "\n" + b.fp_poly(-2, -1, 2, 3)),
                    (f'\t(gr_text "X" (at 30 20) (layer "F.Cu") (uuid "{b.uu()}") '
                     "(effects (font (size 1 1) (thickness 0.15))))")])
    res = _find(tmp_path, text)
    # the footprint polygon is read since SR-3401 (it sits on its own pad: one net, no
    # short); copper text is still KiCad's to report
    assert res["not_checked"] == {"copper_text": 1}
    assert res["copper_graphics"] == 2 and res["footprint_graphics"] == 1
    assert res["violations"] == []


def test_no_tracked_board_has_such_a_short():
    """Acceptance (SR-3375): on every ``.kicad_pcb`` in the repo the check adds nothing."""
    try:
        listed = subprocess.run(["git", "ls-files", "*.kicad_pcb"], cwd=REPO, text=True,
                                capture_output=True, check=True, timeout=60).stdout.split("\n")
    except (OSError, subprocess.SubprocessError) as exc:
        pytest.skip(f"git ls-files unavailable: {exc}")
    boards = [REPO / f for f in listed if f and (REPO / f).is_file()]
    assert len(boards) > 100
    with_graphics, found = 0, {}
    for pcb in boards:
        res = gs.find_graphic_shorts(pcb)
        assert res["checked"] is True
        with_graphics += bool(res["copper_graphics"])
        if res["violations"]:
            found[str(pcb.relative_to(REPO))] = [v["silkroute_short"] for v in res["violations"]]
    assert with_graphics >= 10            # the bandpass, the stub and the IFA boards
    assert found == {}


# -- through run_drc ------------------------------------------------------------
def _project(tmp_path: Path, name: str, text: str) -> Path:
    from kicad_mcp.project_file import ensure_project_file
    p = tmp_path / f"{name}.kicad_pcb"
    p.write_text(text)
    assert ensure_project_file(p, fab_profile=None)["ok"]
    return p


def _errors(report: dict) -> list[dict]:
    return [v for v in report["violations"] if v["severity"] == "error"]


#: The pairs run through real DRC: one per kind of other item.
DRC_PAIRS = ["gr_poly_touch", "gr_poly_overlap", "gr_poly_inside", "gr_rect_touch",
             "gr_circle_overlap", "gr_line_overlap", "track_overlap", "via_overlap",
             "smd_pad_touch", "tht_pad_overlap"]


@needs_cli
@pytest.mark.parametrize("name", DRC_PAIRS)
def test_kicad_itself_reports_nothing_for_the_pair(tmp_path, name):
    """The blind spot, pinned on the bare kicad-cli call (kicad-cli 10.0.0). If this
    fails a KiCad release reports the short: re-measure the SR-3375 matrix and retire
    the pairs it covers from ``drc_graphic_shorts``."""
    from kicad_mcp.cli import KiCadCli
    pcb = _project(tmp_path, name, SILENT[name][0])
    for refill in (False, True):
        raw = KiCadCli()._drc_raw(pcb, report_path=tmp_path / f"raw{int(refill)}.json",
                                  schematic_parity=False, refill_zones=refill)
        assert raw.report is not None, raw.stderr
        assert [v["type"] for v in _errors(raw.report)] == [], (
            "kicad-cli now reports this pair by itself (SR-3375)")
        assert raw.report["unconnected_items"] == []


@needs_cli
@pytest.mark.parametrize("name", DRC_PAIRS)
@pytest.mark.parametrize("refill", [False, True], ids=["stored", "refilled"])
def test_run_drc_reports_the_short_kicad_misses(tmp_path, name, refill):
    from kicad_mcp.drc import run_drc
    text, other, _at = SILENT[name]
    pcb = _project(tmp_path, name, text)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        res = run_drc(pcb, schematic_parity=False, refill_zones=refill)
    errors = _errors(res.report)
    assert [v["type"] for v in errors] == ["shorting_items"]
    assert [i["description"] for i in errors[0]["items"]] == ["Polygon [A] on F.Cu", other]
    assert errors[0]["silkroute_note"] == gs.NOTE
    assert res.graphic_shorts["shorts"] == 1 and res.graphic_shorts["already_reported"] == 0
    assert res.to_dict()["graphic_shorts"]["checked"] is True
    # the report FILE carries it too: consumers that re-read the JSON see the error
    on_disk = json.loads(Path(res.artifacts[0]).read_text())
    assert [v["type"] for v in _errors(on_disk)] == ["shorting_items"]
    assert any("shorting_items" in str(w.message) and "SR-3375" not in str(w.message)
               for w in caught)


@needs_cli
def test_a_short_kicad_already_names_is_not_doubled(tmp_path):
    """With a pad on each net KiCad sees the same contact and names the same two
    items; the merged report holds its one entry, not two."""
    from kicad_mcp.drc import run_drc
    b = B()
    text = b.board([_a(b), b.fp(5.5, 6.5, b.smd(1, 0, 0, 0.6, 0.6), ref="JA"),
                    b.poly(2, 6, 8, 14, 11), b.fp(10, 10, b.smd(2, 0, 0, 0.6, 0.6), ref="JB")])
    res = run_drc(_project(tmp_path, "anchored", text), schematic_parity=False)
    shorting = [v for v in _errors(res.report) if v["type"] == "shorting_items"]
    assert len(shorting) == 1 and "silkroute_note" not in shorting[0]
    assert res.graphic_shorts["shorts"] == 0 and res.graphic_shorts["already_reported"] == 1


@needs_cli
def test_a_clean_board_stays_clean_and_a_warnings_only_run_is_left_alone(tmp_path):
    from kicad_mcp.drc import run_drc
    b = B()
    clean = _project(tmp_path, "clean", b.board([_a(b), b.poly(2, 6, 9, 14, 12)]))
    res = run_drc(clean, schematic_parity=False)
    assert _errors(res.report) == []
    assert res.graphic_shorts["copper_graphics"] == 2 and res.graphic_shorts["shorts"] == 0
    shorted = _project(tmp_path, "shorted", SILENT["gr_poly_touch"][0])
    res = run_drc(shorted, schematic_parity=False, severity="warning")
    assert res.graphic_shorts is None and _errors(res.report) == []
