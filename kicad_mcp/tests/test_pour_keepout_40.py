"""A net the board's own keep-out bars from tracks stays ``unconfirmed`` and says why (#40).

On the bq25622 reference ``switcher_ko_L1`` bars tracks on every layer over ``L1.1``, so the
confirming trace of SR-2802 cannot reach the switch node. The owner accepts copper pour alone
there (2027-01-01). The result used to read as congestion: "no 0.127 mm trace joins its pads".
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.route.autorouter import pour_confirm as pc

import kicad_mcp  # noqa: F401

BOARD = (Path(__file__).parents[2] / "design" / "ground_truth_rubrics_2026-06-08" / "bq_board"
         / "recipe" / "bq.kicad_pcb")

#: ``allow_nets: ["SW"]`` as a build writes it.
RULE = """(version 1)
(rule "ko_switcher_ko_L1"
\t(condition "A.insideArea('switcher_ko_L1') && A.NetName != 'SW'")
\t(constraint disallow track via))
"""


class _NoTrace:
    """A router that lays nothing, as KRT did on ``L1.1`` (``boxed_in_static``)."""

    def available(self):
        return True, ""

    def route_pcb(self, work, out, **_kw):
        self.given = Path(work).read_text()
        Path(out).write_text(self.given)
        return SimpleNamespace(ok=True, reason="", stats={"summary": {
            "boxed_in": [{"net": "SW", "verdict": "boxed_in_static"}]}})


@pytest.fixture
def confirm(monkeypatch, tmp_path):
    monkeypatch.setattr(pc, "stripped_drc", lambda _b, _cli: {
        "open": {"SW": 1, "GND": 2}, "errors": [], "ran": True})

    def run(text: str, dru: str | None = None) -> tuple[dict, str]:
        board = tmp_path / "b.kicad_pcb"
        board.write_text(text)
        if dru is not None:
            board.with_suffix(".kicad_dru").write_text(dru)
        krt = _NoTrace()
        out = tmp_path / "out.kicad_pcb"
        res = pc.confirm_pour_nets(board, out_pcb=out, cli=object(), width_mm=0.127, backend=krt)
        return res, krt.given + out.read_text()
    return run


def test_the_switch_net_is_unconfirmed_and_the_keepout_is_named(confirm):
    res, written = confirm(BOARD.read_text())
    sw = res["nets"]["SW"]
    assert res["checked"] is True and "SW" in res["unconfirmed"] and res["confirmed"] == []
    assert sw["status"] == "unconfirmed"
    assert sw["tracks_barred_by"] == [{"keepout": "switcher_ko_L1", "pads": ["L1.1"]}]
    assert "switcher_ko_L1" in sw["reason"] and "L1.1" in sw["reason"]
    assert "copper pour alone" in sw["reason"]
    assert "1 link(s) still open" in sw["reason"] and "boxed_in_static" in sw["reason"]
    # nothing is loosened: the router and the written board both have the keep-out as it was
    assert written.count("(tracks not_allowed)") == 2 * BOARD.read_text().count(
        "(tracks not_allowed)") > 0


def test_a_net_open_for_another_reason_does_not_blame_the_keepout(confirm):
    """C5.2 (GND) lies half inside the same area: a track can reach its other half."""
    gnd = confirm(BOARD.read_text())[0]["nets"]["GND"]
    assert gnd["status"] == "unconfirmed"
    assert "tracks_barred_by" not in gnd and "keep-out" not in gnd["reason"]


@pytest.mark.parametrize("edit", [
    ("(tracks not_allowed)", "(tracks allowed)"),
    ('(layers "F.Cu" "In1.Cu" "In2.Cu" "B.Cu")', '(layers "F.Cu" "In1.Cu" "In2.Cu")'),
], ids=["tracks allowed", "a via reaches the free layer"])
def test_an_area_that_leaves_a_way_in_is_not_blamed(confirm, edit):
    text = BOARD.read_text()
    assert edit[0] in text
    sw = confirm(text.replace(*edit))[0]["nets"]["SW"]
    assert sw["status"] == "unconfirmed" and "tracks_barred_by" not in sw


def test_an_area_that_lets_the_net_in_is_not_blamed(confirm):
    """``allow_nets``: the zone's flag is shut for a router, the rule excuses the net."""
    from silkrein.core.keepout_zone_flags import allowed_areas
    assert allowed_areas(RULE)["switcher_ko_L1"]["nets"] == ["SW"]
    sw = confirm(BOARD.read_text(), RULE)[0]["nets"]["SW"]
    assert sw["status"] == "unconfirmed" and "tracks_barred_by" not in sw


def test_a_through_hole_pad_under_an_all_layer_keepout_is_covered():
    """A through-hole pad's layers are written ``*.Cu``; the area's are real names."""
    from dataclasses import replace

    from silkrein.core.analysis.pdn_parse import _parse_pcb
    from silkrein.route.autorouter import pour_keepout as pk

    geo = _parse_pcb(BOARD)
    copper = list(geo["copper_layers"])
    area = next(a for a in geo["keepouts"] if a.name == "switcher_ko_L1")
    pad = next(p for p in geo["all_pads"] if (p.ref, str(p.number)) == ("L1", "1"))
    assert pk._covers(area, pad, copper)
    through = replace(pad, layers=("*.Cu",))
    assert pk._covers(replace(area, layers=list(copper)), through, copper)
    assert not pk._covers(replace(area, layers=["F.Cu"]), through, copper)
