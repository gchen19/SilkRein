"""SR-1933 — a finish closure goes back on its own; the net's clean closures stay.

rp2040_min as ``place_board`` places it at 64 x 36: the cooperative finish
joined seven GND islands and VBUS, ONE GND closure through a via with a
0.075 mm annulus and VBUS along the board edge at 0.45 mm. The SR-1864 rollback
unit was the net, so "GND" went back whole and six clean closures went with it
(10 open where the finish minus its two bad closures leaves 4).

Route-free: the geometry of "which copper does this violation name"
(:func:`finish_adoption.offending_closures`), the text surgery, the bounded
ladder in :func:`finish_adoption.judge_finish`, and the orchestrator seam.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.autorouter import finish_adoption as fa
from kicad_mcp.autorouter import orchestrator

from .test_finish_adoption_1864 import (  # noqa: F401  (``board`` is a fixture)
    ScriptedCli,
    StubBackend,
    _krt_finish,
    board,
)

HEAD = ('(kicad_pcb\n\t(version 20241229)\n\t(net 0 "")\n\t(net 1 "GND")\n\t(net 2 "VBUS")\n'
        '\t(footprint "x"\n\t\t(layer "F.Cu")\n\t\t(pad "1" smd rect (at 0 0) (size 1 1) '
        '(layers "F.Cu") (net 1 "GND"))\n\t)\n')


def seg(net: str, x1, y1, x2, y2, *, layer: str = "F.Cu", width: float = 0.2, tag: str = "") -> str:
    """A track in the form Freerouting's import writes (multi-line, uuid)."""
    return (f'(segment\n\t\t(start {x1} {y1})\n\t\t(end {x2} {y2})\n\t\t(width {width})\n'
            f'\t\t(layer "{layer}")\n\t\t(net "{net}")\n\t\t(uuid "{tag or "u"}")\n\t)')


def krt_seg(net: str, x1, y1, x2, y2, *, layer: str = "F.Cu", width: float = 0.2) -> str:
    """A track in the form the KRT finish writes (one line, no uuid)."""
    return (f'(segment (start {x1} {y1}) (end {x2} {y2}) (width {width}) '
            f'(layer "{layer}") (net "{net}") )')


def krt_via(net: str, x, y, *, size: float = 0.6, drill: float = 0.3) -> str:
    return f'(via (at {x} {y}) (size {size}) (drill {drill}) (layers "F.Cu" "B.Cu") (net "{net}") )'


def pcb(*copper: str) -> str:
    return HEAD + "".join("\t" + c + "\n" for c in copper) + ")\n"


def err(vtype: str, desc: str, x: float | None = None, y: float | None = None) -> dict:
    item: dict = {"description": desc}
    if x is not None:
        item["pos"] = {"x": x, "y": y}
    return {"type": vtype, "severity": "error", "items": [item]}


def rep(violations: list[dict], unconnected: int) -> dict:
    return {"violations": violations, "unconnected_items": [{"n": i} for i in range(unconnected)]}


# Freerouting's board: a GND trunk along y = 10, and a short VBUS stub.
FR_GND = [seg("GND", 0, 10, 10, 10, tag="fr-trunk-a"), seg("GND", 10, 10, 20, 10, tag="fr-trunk-b")]
FR_VBUS = [seg("VBUS", 0, 30, 5, 30, width=0.5, tag="fr-vbus")]
FR = pcb(*FR_GND, *FR_VBUS)

# The finish adds three GND closures off the trunk, each "track up to a via
# into the B.Cu pour", and one VBUS run. Closure B's via is sub-fab.
CLEAN_A = [krt_seg("GND", 2, 10, 2, 14), krt_via("GND", 2, 14)]
BAD_B = [krt_seg("GND", 10, 10, 10, 12), krt_seg("GND", 10, 12, 11, 13),
         krt_via("GND", 11, 13, size=0.45)]
CLEAN_C = [krt_seg("GND", 18, 10, 18, 14), krt_via("GND", 18, 14)]
VBUS_EDGE = [krt_seg("VBUS", 5, 30, 5, 0.7, width=0.5), krt_seg("VBUS", 5, 0.7, 40, 0.7, width=0.5)]
FIN = pcb(*FR_GND, *FR_VBUS, *CLEAN_A, *BAD_B, *CLEAN_C, *VBUS_EDGE)

ANNULAR = err("annular_width", "Via [GND] on F.Cu - B.Cu", 11, 13)
EDGE = err("copper_edge_clearance", "Track [VBUS] on F.Cu, length 35.0000 mm", 5, 0.7)


def _blocks(text: str, closure: dict) -> list[str]:
    return [fa._geometry(text[a:b]) for a, b in closure["spans"]]


# --------------------------------------------------------------------------
# which copper a violation names
# --------------------------------------------------------------------------

def test_one_bad_via_names_its_own_closure_not_the_net():
    """The rp2040_min GND case: three closures on one net, one sub-fab via."""
    (c,) = fa.offending_closures(FR, FIN, rep([ANNULAR], 0))
    assert c["net"] == "GND" and (c["tracks"], c["vias"]) == (2, 1)
    assert c["errors"] == ["annular_width"] and c["at"] == [(11.0, 13.0)]
    assert sorted(_blocks(FIN, c)) == sorted(map(fa._geometry, BAD_B))
    assert c["restore"] == []

    out = fa.rollback_closures(FIN, [c])
    for kept in CLEAN_A + CLEAN_C + VBUS_EDGE:
        assert kept in out
    for gone in BAD_B:
        assert gone not in out
    assert "fr-trunk-a" in out and "fr-trunk-b" in out
    # … where the whole-net rollback this replaces drops A and C as well
    whole = fa.rollback_nets(FR, FIN, ["GND"])
    assert CLEAN_A[0] not in whole and CLEAN_C[1] not in whole
    # the surgery leaves a board: one top-level form, balanced
    assert out.count("(") == out.count(")") and out.rstrip().endswith(")")


def test_a_track_violation_takes_the_whole_run_it_is_part_of():
    """VBUS: the edge-hugging track is named; the leg that only led to it goes too."""
    (c,) = fa.offending_closures(FR, FIN, rep([EDGE], 0))
    assert c["net"] == "VBUS" and (c["tracks"], c["vias"]) == (2, 0)
    out = fa.rollback_closures(FIN, [c])
    assert all(blk not in out for blk in VBUS_EDGE) and "fr-vbus" in out
    assert all(blk in out for blk in CLEAN_A + BAD_B + CLEAN_C)


def test_the_run_stops_where_it_meets_copper_that_stays():
    """A bad via at the end of a spur: the spur goes, the closure it branched
    off (a junction of three finish tracks, and a via that still has a track)
    stays."""
    through = [krt_seg("GND", 10, 10, 10, 12), krt_seg("GND", 10, 12, 10, 14),
               krt_via("GND", 10, 14)]
    spur = [krt_seg("GND", 10, 12, 12, 12), krt_seg("GND", 12, 12, 13, 13),
            krt_via("GND", 13, 13, size=0.45)]
    fin = pcb(*FR_GND, *through, *spur)
    (c,) = fa.offending_closures(FR, fin, rep([err("annular_width", "Via [GND]", 13, 13)], 0))
    assert sorted(_blocks(fin, c)) == sorted(map(fa._geometry, spur))
    out = fa.rollback_closures(fin, [c])
    assert all(blk in out for blk in through)


def test_a_via_that_is_left_with_no_track_goes_with_its_run():
    """Bad TRACK between the trunk and a via: the via would be left alone in
    the pour, so it is part of the closure; a via on another layer's track is not."""
    fin = pcb(*FR_GND, krt_seg("GND", 10, 10, 10, 13), krt_via("GND", 10, 13),
              krt_seg("GND", 4, 10, 4, 13), krt_via("GND", 4, 13),
              krt_seg("GND", 4, 13, 4, 16, layer="B.Cu"))
    bad_a = fa.offending_closures(FR, fin, rep([err("clearance", "Track [GND]", 10, 10)], 0))
    assert [(c["tracks"], c["vias"]) for c in bad_a] == [(1, 1)]
    bad_b = fa.offending_closures(FR, fin, rep([err("clearance", "Track [GND]", 4, 10)], 0))
    assert [(c["tracks"], c["vias"]) for c in bad_b] == [(1, 0)]      # its via keeps a B.Cu track


def test_freerouting_copper_the_finish_replaced_comes_back_with_the_closure():
    """The finish tidies the nets it routes: here it straightened Freerouting's
    two-segment stub into one and ran on from its end. Taking the run out
    without putting the stub back would leave the net with LESS than
    Freerouting gave it."""
    fr = pcb(*FR_GND, seg("GND", 20, 10, 21, 11, tag="fr-stub-1"),
             seg("GND", 21, 11, 22, 11, tag="fr-stub-2"))
    fin = pcb(*FR_GND, krt_seg("GND", 20, 10, 22, 11), krt_seg("GND", 22, 11, 25, 11),
              krt_via("GND", 25, 11, size=0.45))
    (c,) = fa.offending_closures(fr, fin, rep([err("annular_width", "Via [GND]", 25, 11)], 0))
    assert (c["tracks"], c["vias"]) == (2, 1) and len(c["restore"]) == 2
    out = fa.rollback_closures(fin, [c])
    assert "fr-stub-1" in out and "fr-stub-2" in out and "(start 22 11)" not in out
    assert fa.changed_nets(fr, out) == []          # GND is exactly Freerouting's again


def test_copper_written_twice_is_one_piece():
    """The finish writes some segments twice; a twin must not hold its twin up."""
    twice = krt_seg("GND", 10, 10, 10, 13)
    fin = pcb(*FR_GND, twice, twice, krt_via("GND", 10, 13, size=0.45))
    (c,) = fa.offending_closures(FR, fin, rep([err("annular_width", "Via [GND]", 10, 13)], 0))
    assert (c["tracks"], c["vias"]) == (2, 1)
    assert twice not in fa.rollback_closures(fin, [c])


def test_a_violation_between_two_finish_objects_takes_only_the_one_that_must_go():
    """rp2040_min on its own outline (pin_order="always"): the finish's sub-fab
    GND via also sits 0.245 mm from a QSPI_SD3 track the finish laid. The via
    has to go for its annulus; with it gone the track was never wrong, so the
    QSPI_SD3 closure stays (the net rule put both nets back: 5 open -> 9)."""
    sd3 = [krt_seg("SD3", 0, 12.6, 30, 12.6, layer="B.Cu")]
    fin = pcb(*FR_GND, *BAD_B, *sd3).replace('(net 2 "VBUS")', '(net 2 "VBUS")\n\t(net 3 "SD3")')
    hole = {"type": "hole_clearance", "severity": "error", "items": [
        {"description": "Track [SD3] on B.Cu, length 30.0000 mm", "pos": {"x": 0, "y": 12.6}},
        {"description": "Via [GND] on F.Cu - B.Cu", "pos": {"x": 11, "y": 13}}]}
    (c,) = fa.offending_closures(FR, fin, rep([hole, ANNULAR], 0))
    assert c["net"] == "GND" and c["errors"] == ["annular_width", "hole_clearance"]
    assert sd3[0] in fa.rollback_closures(fin, [c])
    # with nothing to choose between them one of the two goes, and which one
    # does not depend on the order the report lists them in
    (alone,) = fa.offending_closures(FR, fin, rep([hole], 0))
    flipped = {**hole, "items": hole["items"][::-1]}
    (alone_flipped,) = fa.offending_closures(FR, fin, rep([flipped], 0))
    assert alone["net"] == alone_flipped["net"]
    assert (alone["tracks"], alone["vias"]) == (alone_flipped["tracks"], alone_flipped["vias"])


def test_an_item_names_the_kind_of_copper_it_says():
    """A via sits on the ends of its tracks, so a position alone is ambiguous:
    "Via …" at that point names the via, "Track … on B.Cu" the B.Cu track."""
    fin = pcb(*FR_GND, krt_seg("GND", 10, 10, 10, 13), krt_via("GND", 10, 13),
              krt_seg("GND", 10, 13, 10, 16, layer="B.Cu"))
    (v,) = fa.offending_closures(FR, fin, rep([err("annular_width", "Via [GND] on F.Cu - B.Cu",
                                                   10, 13)], 0))
    assert (v["tracks"], v["vias"]) == (2, 1)        # both tracks hang off the via
    (tr,) = fa.offending_closures(FR, fin, rep([err("clearance", "Track [GND] on B.Cu, length 3 mm",
                                                    10, 13)], 0))
    assert (tr["tracks"], tr["vias"]) == (1, 0)      # the B.Cu track only; the via keeps F.Cu


def test_what_cannot_be_traced_to_finish_copper_names_nothing():
    """No position, a position on Freerouting's own copper, a violation the
    Freerouting board already had, a type outside the added ones: each falls
    through to the whole-net rollback instead of a guess."""
    no_pos = err("annular_width", "Via [GND] on F.Cu - B.Cu")
    assert fa.offending_closures(FR, FIN, rep([no_pos], 0)) == []
    on_fr = err("clearance", "Track [GND] on F.Cu", 15, 10)
    assert fa.offending_closures(FR, FIN, rep([on_fr], 0)) == []
    assert fa.offending_closures(FR, FIN, rep([ANNULAR], 0), fr_report=rep([ANNULAR], 3)) == []
    assert fa.offending_closures(FR, FIN, rep([ANNULAR], 0), types={"clearance"}) == []
    zone = err("clearance", "Zone [GND] on B.Cu", 500, 500)
    assert fa.offending_closures(FR, FIN, rep([zone], 0)) == []
    warn = {**ANNULAR, "severity": "warning"}
    assert fa.offending_closures(FR, FIN, rep([warn], 0)) == []


# --------------------------------------------------------------------------
# the ladder: closures, then whole nets, every step a fresh grade
# --------------------------------------------------------------------------

def _judge(tmp_path: Path, grades: dict[str, dict], fin: str = FIN, **kw):
    fr_b, fin_b = tmp_path / "fr.kicad_pcb", tmp_path / "x.finished.kicad_pcb"
    fr_b.write_text(FR)
    fin_b.write_text(fin)
    seen: list[str] = []

    def grade(b: Path) -> dict:
        seen.append(b.name)
        return grades[b.name]

    adopt, summary = fa.judge_finish(fr_b, fin_b, fr_report=rep([], 5), grade=grade,
                                     workdir=tmp_path, **kw)
    return adopt, summary, seen


STARVED = {"type": "starved_thermal", "severity": "error", "items": [
    {"description": "Zone [GND] on F.Cu, priority 0", "pos": {"x": 0, "y": 0}},
    {"description": "PTH pad 2 [GND] of J1", "pos": {"x": 11, "y": 13}}]}


def _spokes(joined: bool, ran: list):
    def add(pcb_file: Path) -> dict:
        ran.append(pcb_file.name)
        if joined:
            text = pcb_file.read_text().rstrip()[:-1]
            pcb_file.write_text(text + krt_seg("GND", 90, 90, 91, 90) + ")")
        return {"checked": True, "starved": 1, "joined": [{"pad": "J1.2"}] if joined else []}
    return add


def test_a_finish_that_only_starves_pads_gets_spokes_and_loses_nothing(tmp_path):
    """The error names the pad's own net, whose copper never cut a spoke (#1138)."""
    ran: list = []
    adopt, s, _ = _judge(tmp_path, {
        "x.finished.kicad_pcb": rep([STARVED], 1),
        "x.finished.spokes.kicad_pcb": rep([], 1)}, spokes=_spokes(True, ran))
    assert adopt.name == "x.finished.spokes.kicad_pcb" and ran == [adopt.name]
    assert s["rolled_back_closures"] == [] and s["rolled_back_nets"] == []
    assert s["finish_drc_errors_added_by_type"] == {"starved_thermal": 1}
    assert s["errors_added_by_type"] == {} and s["pad_spokes"]["joined"]
    assert all(blk in adopt.read_text() for blk in CLEAN_A + CLEAN_C + BAD_B + VBUS_EDGE)


def test_other_errors_go_back_first_and_a_starved_pad_blames_nothing(tmp_path):
    """The pad lies on GND copper of the finish, which stays; only the edge error's goes."""
    ran: list = []
    adopt, s, seen = _judge(tmp_path, {
        "x.finished.kicad_pcb": rep([STARVED, EDGE], 1),
        "x.finished.cl1.kicad_pcb": rep([STARVED], 2),
        "x.finished.spokes.kicad_pcb": rep([], 2)}, spokes=_spokes(True, ran))
    assert seen == ["x.finished.kicad_pcb", "x.finished.cl1.kicad_pcb",
                    "x.finished.spokes.kicad_pcb"]
    assert [c["net"] for c in s["rolled_back_closures"]] == ["VBUS"]
    assert all(blk in adopt.read_text() for blk in BAD_B)


@pytest.mark.parametrize("did", [
    {"checked": True, "joined": []},
    {"checked": True, "joined": [{"pad": "J2.1"}]},
    {"checked": False, "reason": "no time", "joined": []}], ids=["none fits", "not all", "no time"])
@pytest.mark.parametrize("others", [0, 1, 2])
def test_a_finish_the_spokes_do_not_save_is_rolled_back_as_without_them(tmp_path, did, others):
    """From its start: with other errors too, those had used up the rounds the pad needs."""
    clean_a = err("annular_width", "Via [GND] on F.Cu - B.Cu", 2, 14)
    in_turn = [(EDGE, VBUS_EDGE), (clean_a, CLEAN_A)][:others]

    class Grades:
        """Each error while its copper is there; of the others KiCad names one at a time."""
        def __getitem__(self, name: str) -> dict:
            text = (tmp_path / name).read_text()
            now = [e for e, copper in in_turn if copper[-1] in text][:1]
            gone = sum(copper[-1] not in text for copper in (CLEAN_A, BAD_B, VBUS_EDGE))
            return rep(now + [STARVED] * (BAD_B[-1] in text), 1 + gone)

    def add(pcb_file: Path) -> dict:
        text = pcb_file.read_text().rstrip()[:-1]
        pcb_file.write_text(text + krt_seg("GND", 90, 90, 91, 90) + ")")
        return dict(did)

    plain, p, _ = _judge(tmp_path, Grades())
    text = plain.read_text()
    adopt, s, seen = _judge(tmp_path, Grades(), spokes=add)
    assert adopt.read_text() == text and BAD_B[-1] not in text and CLEAN_C[-1] in text
    assert s.pop("pad_spokes").get("kept") == (False if did["joined"] else None)
    assert s == p
    assert ("x.finished.spokes.kicad_pcb" in seen) == bool(did["joined"])


def test_a_caller_without_spokes_rolls_back_as_before(tmp_path):
    adopt, _, seen = _judge(tmp_path, {
        f"x.finished{k}.kicad_pcb": rep([STARVED], 1) for k in ("", ".cl1", ".cl2", ".rb1")})
    assert adopt is None and "x.finished.cl1.kicad_pcb" in seen


def test_the_spokes_step_stays_inside_the_routes_budget(monkeypatch):
    from silkrein.route import pad_spokes
    from silkrein.route.autorouter.deadline import Deadline
    given: list = []
    monkeypatch.setattr(pad_spokes, "add_pad_spokes",
                        lambda b, **kw: given.append(kw["timeout_s"]) or {"joined": []})
    for budget in (1000.0, 60.0, 5.0):
        clock = Deadline(budget, clock=lambda: 0.0)
        did = pad_spokes.within(clock, rules_from="p", cli=None)(Path("b"))
        assert clock.stages[0]["stage"] == "pad_spokes"
    assert given == [pad_spokes.STEP_S, 60.0]
    assert did["checked"] is False and "not started" in did["reason"]


def test_no_spokes_for_a_finish_that_routes_no_more(tmp_path):
    ran: list = []
    adopt, s, _ = _judge(tmp_path, {
        f"x.finished{k}.kicad_pcb": rep([STARVED], 5)
        for k in ("", ".again.cl1", ".again.cl2", ".again.rb1")}, spokes=_spokes(True, ran))
    assert adopt is None and ran == [] and "pad_spokes" not in s


def test_the_bad_closures_go_back_and_the_nets_clean_closures_are_adopted(tmp_path):
    adopt, s, seen = _judge(tmp_path, {
        "x.finished.kicad_pcb": rep([ANNULAR, EDGE], 1),
        "x.finished.cl1.kicad_pcb": rep([], 3)})
    assert adopt is not None and seen == ["x.finished.kicad_pcb", "x.finished.cl1.kicad_pcb"]
    assert s["rolled_back_nets"] == []                      # no net went back whole
    assert s["rolled_back_closures"] == [
        {"net": "GND", "tracks": 2, "vias": 1, "restored": 0, "errors": ["annular_width"],
         "at": [[11.0, 13.0]]},
        {"net": "VBUS", "tracks": 2, "vias": 0, "restored": 0,
         "errors": ["copper_edge_clearance"], "at": [[5.0, 0.7]]}]
    assert (s["finish_unrouted"], s["finished_unrouted"]) == (1, 3)
    assert s["finish_drc_errors_added_by_type"] == {"annular_width": 1, "copper_edge_clearance": 1}
    assert s["errors_added_by_type"] == {} and "rejected_reason" not in s
    shipped = adopt.read_text()
    assert all(blk in shipped for blk in CLEAN_A + CLEAN_C)
    assert all(blk not in shipped for blk in BAD_B + VBUS_EDGE)


def test_a_net_that_still_offends_after_its_closures_went_back_goes_back_whole(tmp_path):
    """The verdict is a fresh DRC every time: closures first (twice at most),
    then the SR-1864 whole-net rollback, and only a board that passes is adopted."""
    still = err("clearance", "Track [GND] on F.Cu", 2, 10)       # on clean closure A
    again = err("clearance", "Track [GND] on F.Cu", 18, 10)      # then on C
    adopt, s, seen = _judge(tmp_path, {
        "x.finished.kicad_pcb": rep([ANNULAR], 1),
        "x.finished.cl1.kicad_pcb": rep([still], 2),
        "x.finished.cl2.kicad_pcb": rep([again], 3),
        "x.finished.rb1.kicad_pcb": rep([], 4)})
    assert seen == ["x.finished.kicad_pcb", "x.finished.cl1.kicad_pcb",
                    "x.finished.cl2.kicad_pcb", "x.finished.rb1.kicad_pcb"]
    assert len([n for n in seen if ".cl" in n]) == fa.MAX_CLOSURE_ROUNDS
    assert adopt is not None and s["rolled_back_nets"] == ["GND"]
    assert [c["at"] for c in s["rolled_back_closures"]] == [[[11.0, 13.0]], [[2.0, 10.0]]]
    shipped = adopt.read_text()
    assert all(blk not in shipped for blk in CLEAN_A + BAD_B + CLEAN_C)   # GND is Freerouting's
    assert all(blk in shipped for blk in VBUS_EDGE)                       # VBUS's finish stays


def test_a_finish_that_cannot_be_made_legal_is_still_refused(tmp_path):
    """Taking closures out is not a way round the rule (SR-1864): errors that
    survive every rollback refuse the whole finish."""
    short = err("shorting_items", "Pad [GND]", 0, 0)             # names no finish copper
    adopt, s, _ = _judge(tmp_path, {
        "x.finished.kicad_pcb": rep([ANNULAR], 1),
        "x.finished.cl1.kicad_pcb": rep([short], 2),
        "x.finished.rb1.kicad_pcb": rep([short], 4)})
    assert adopt is None and "ADDS DRC errors" in s["rejected_reason"]
    assert s["errors_added_by_type"] == {"shorting_items": 1}


def test_closures_that_cost_every_connection_gained_are_not_adopted(tmp_path):
    adopt, s, _ = _judge(tmp_path, {
        "x.finished.kicad_pcb": rep([ANNULAR], 4),
        "x.finished.cl1.kicad_pcb": rep([], 5)})
    assert adopt is None and "routes no more" in s["rejected_reason"]


def test_a_report_without_positions_takes_the_whole_net_path_unchanged(tmp_path):
    adopt, s, seen = _judge(tmp_path, {
        "x.finished.kicad_pcb": rep([err("annular_width", "Via [GND] on F.Cu - B.Cu")], 1),
        "x.finished.rb1.kicad_pcb": rep([], 4)})
    assert adopt is not None and seen == ["x.finished.kicad_pcb", "x.finished.rb1.kicad_pcb"]
    assert s["rolled_back_closures"] == [] and s["rolled_back_nets"] == ["GND"]


# --------------------------------------------------------------------------
# the orchestrator seam
# --------------------------------------------------------------------------

def test_autoroute_ships_the_finish_minus_its_bad_closure(board, monkeypatch, tmp_path):  # noqa: F811
    """Through ``autoroute(cooperative=True)``: the finish adds a clean VOUT
    closure and a sub-fab VOUT via; the via goes back, the clean closure ships,
    and the result names the closure."""
    clean = '\t' + krt_seg("VOUT", 99, 50, 101, 50) + '\n'
    bad = '\t' + krt_via("VOUT", 100, 60, size=0.45, drill=0.2) + '\n'
    _krt_finish(monkeypatch, clean + bad)
    ScriptedCli.reports = {
        "routed.coopcount.kicad_pcb": rep([], 4),
        "finished.coopcount.kicad_pcb": rep(
            [err("drill_out_of_range", "Via [VOUT] on F.Cu - B.Cu", 100, 60)], 1),
        "finished.cl1.coopcount.kicad_pcb": rep([], 2),
        "vd.routed.kicad_pcb": rep([], 2),
    }
    out = tmp_path / "ship" / "vd.routed.kicad_pcb"
    r = orchestrator.autoroute(board, StubBackend(), cooperative=True, out_pcb=out)
    c = r["cooperative"]
    assert c["adopted"] is True and c["rolled_back_nets"] == []
    assert c["rolled_back_closures"] == [
        {"net": "VOUT", "tracks": 0, "vias": 1, "restored": 0,
         "errors": ["drill_out_of_range"], "at": [[100.0, 60.0]]}]
    shipped = out.read_text()
    assert "(start 99 50)" in shipped and "(drill 0.2)" not in shipped
    assert r["unconnected_after"] == 2 and r["drc_errors_by_type"] == {}
