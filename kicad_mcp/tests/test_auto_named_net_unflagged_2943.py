"""SR-2943 — an auto-named net drawn as wire gets no flag when no place for one is free,
and the board takes the name KiCad gives the wire.

``one_global_label`` gives every board-level net drawn only as wire one NEW global flag
so the schematic's net name equals the board's (SR-1797). For a net the spec calls
``Net-(J8-Pad5)`` — a name KiCad made up for the source design — the flag says what the
wire says. The owner's decision (option 1): when that flag has no free place it is not
drawn, KiCad names the net itself, and ``build_project``'s board follows the schematic.

Pinned here:

* the rule in the pass — auto-named AND costly ⇒ no flag, named in
  ``unflagged_auto_named``; and its true negatives: an author-named net keeps its costly
  flag, an auto-named net with a free place keeps its flag, and the lever OFF, a search
  the work bound cut short and a sheet kicad-cli could not read all keep the flag;
* the board side as a pure function — what is followed, and what never is (an author's
  name, a name a label gave, a split, a name another net holds);
* the build — the unflagged net's pads carry KiCad's name, ``netlist_partition`` is
  ``ok`` with no ``renamed``, the result NAMES the nets it followed, and
  ``--schematic-parity`` has no ``net_conflict``.
"""
from __future__ import annotations

import json
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb import auto_net_follow as anf
from kicad_mcp.authoring.sch import one_global_label as ogl
from kicad_mcp.authoring.sch.emit import emit_label, emit_wire_segment

REF = Path(__file__).parent / "datasets" / "hand_authored_references"
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
_U = "00000000-0000-4000-8000-{:012d}"
AUTO = "Net-(U1-Pad1)"


# --- the pass ------------------------------------------------------------------------

# One 2.54 mm wire from U1.1 to U2.1: no run point inside it, so a NEW flag has exactly
# six places — each tip outward, up and down. ``_walled`` stands a foreign label across
# every one of them; ``_open`` leaves them all clear.
OWN = ((10.16, 20.32), (12.7, 20.32))
_WALLS = (
    ((-2.54, 20.32), 0, "left"),      # across the left tip's outward flag
    ((17.78, 20.32), 0, "left"),      # across the right tip's
    ((2.54, 12.7), 0, "left"),        # across both upward flags
    ((2.54, 27.94), 0, "left"),       # across both downward flags
)


def _sheet(tmp_path, walls=()):
    blocks = [emit_wire_segment(*OWN, _U.format(1))]
    for i, (at, rot, just) in enumerate(walls, 10):
        blocks.append(emit_wire_segment((at[0] - 2.54, at[1]), at, _U.format(i)))
        blocks.append(emit_label(f"A_LONG_WALL_OF_TEXT_{i}", at, _U.format(i + 50), justify=just,
                                 rotation_deg=rot))
    sch = tmp_path / "s.kicad_sch"
    sch.write_text("(kicad_sch\n" + "".join(b + "\n" for b in blocks) + ")\n")
    return sch


def _walled(tmp_path):
    return _sheet(tmp_path, _WALLS)


class _Part:
    at_mm = None            # no solved position: the emit shift stays (0, 0)

    def __init__(self, ref):
        self.ref = ref


def _circuit(name):
    net = type("Net", (), {"name": name, "nodes": (("U1", "1"), ("U2", "1"))})()
    return type("Circuit", (), {"nets": (net,)})()


def _fake(monkeypatch, *, kicad_reads=True):
    """Pin tips at the wire's ends, and a kicad-cli stand-in: an (empty) netlist the
    guard can compare, or none at all."""
    from kicad_mcp.authoring.sch import geometry
    tips = {("U1", "1"): OWN[0], ("U2", "1"): OWN[1]}
    outs = {("U1", "1"): (-1.0, 0.0), ("U2", "1"): (1.0, 0.0)}
    monkeypatch.setattr(geometry, "pin_world_position",
                        lambda part, pad, cat: tips[(part.ref, pad)])
    monkeypatch.setattr(geometry, "pin_outward_unit", lambda part, pad, cat: outs[(part.ref, pad)])
    monkeypatch.setattr(ogl, "_netlist",
                        lambda sch: ET.Element("export") if kicad_reads else None)
    return {"U1": _Part("U1"), "U2": _Part("U2")}


def _promote(sch, name, parts):
    return ogl.promote_one_label_per_net(sch, {name: "bidirectional"}, circuit=_circuit(name),
                                         parts=parts, catalog=object())


def _flags(sch, name):
    return len(re.findall(rf'\(global_label "{re.escape(name)}"', sch.read_text()))


def test_an_auto_named_net_with_no_free_place_gets_no_flag(tmp_path, monkeypatch):
    parts, sch = _fake(monkeypatch), _walled(tmp_path)
    before = sch.read_text()
    rep = _promote(sch, AUTO, parts)
    assert [u["net"] for u in rep["unflagged_auto_named"]] == [AUTO]
    u = rep["unflagged_auto_named"][0]
    assert tuple(u["lex"]) > tuple(u["was"]), "the report says what the flag would have cost"
    assert rep["promoted"] == [] and rep["added"] == [] and rep["costly"] == []
    assert rep["unlabelled"] == [], "left alone on purpose is not 'could not be labelled'"
    assert _flags(sch, AUTO) == 0 and sch.read_text() == before


def test_an_author_named_net_keeps_its_costly_flag(tmp_path, monkeypatch):
    """True negative: the same wire in the same walls, with a name somebody chose."""
    parts, sch = _fake(monkeypatch), _walled(tmp_path)
    rep = _promote(sch, "SENSE_A", parts)
    assert rep["unflagged_auto_named"] == []
    assert rep["added"] == ["SENSE_A"] and [c["net"] for c in rep["costly"]] == ["SENSE_A"]
    assert _flags(sch, "SENSE_A") == 1


def test_an_auto_named_net_with_a_free_place_keeps_its_flag(tmp_path, monkeypatch):
    """True negative: the rule is about a flag with NO free place, not about the name."""
    parts, sch = _fake(monkeypatch), _sheet(tmp_path)
    rep = _promote(sch, AUTO, parts)
    assert rep["unflagged_auto_named"] == [] and rep["costly"] == []
    assert rep["added"] == [AUTO] and _flags(sch, AUTO) == 1
    assert rep["lex_after"] <= rep["lex_before"]


def test_off_the_costly_flag_ships_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(ogl, "UNFLAG_AUTO_NAMED", False)
    parts, sch = _fake(monkeypatch), _walled(tmp_path)
    rep = _promote(sch, AUTO, parts)
    assert rep["unflagged_auto_named"] == []
    assert rep["added"] == [AUTO] and [c["net"] for c in rep["costly"]] == [AUTO]
    assert _flags(sch, AUTO) == 1


def test_a_sheet_kicad_cannot_read_keeps_the_flag(tmp_path, monkeypatch):
    """The board follows the NETLIST's name. No netlist, no name to follow — so the
    flag, which carries the spec's name without kicad-cli's help, stays."""
    parts, sch = _fake(monkeypatch, kicad_reads=False), _walled(tmp_path)
    rep = _promote(sch, AUTO, parts)
    assert rep["unflagged_auto_named"] == [] and rep["added"] == [AUTO]
    assert rep["guard"] == "unverified" and _flags(sch, AUTO) == 1


def test_a_search_the_work_bound_cut_short_keeps_the_flag(tmp_path, monkeypatch):
    """SR-3114: with the bound spent only the first candidate was scored, so "no free
    place" was not established."""
    from kicad_mcp.authoring.sch_gd import work_bound
    monkeypatch.setattr(work_bound, "spent", lambda name: name == "one_global_label")
    parts, sch = _fake(monkeypatch), _walled(tmp_path)
    rep = _promote(sch, AUTO, parts)
    assert rep["unflagged_auto_named"] == [] and rep["added"] == [AUTO]


# --- the board follows ---------------------------------------------------------------

def _board(nets: dict, pads: list) -> str:
    """A board in the emitter's dialect: ``nets`` is ``{id: name}``, ``pads`` is
    ``[(ref, pad, net id)]``; one track on net 1."""
    by_ref: dict = {}
    for ref, pad, nid in pads:
        by_ref.setdefault(ref, []).append((pad, nid))
    out = ["(kicad_pcb\n", '\t(net 0 "")\n']
    out += [f'\t(net {i} "{n}")\n' for i, n in sorted(nets.items())]
    for ref, ps in by_ref.items():
        out.append(f'\t(footprint "x"\n\t\t(property "Reference" "{ref}")\n')
        out += [f'\t\t(pad "{p}" smd rect (at 0 0) (net {i} "{nets[i]}"))\n' for p, i in ps]
        out.append("\t)\n")
    out.append("\t(segment (start 0 0) (end 1 0) (net 1))\n")
    out.append('\t(zone (net 1) (net_name "' + nets[1] + '"))\n)\n')
    return "".join(out)


_PADS = [("J8", "5", 1), ("R1", "2", 1), ("J8", "6", 2), ("R1", "1", 3)]
_NETS = {1: "Net-(J8-Pad5)", 2: "VSENSE", 3: "Net-(R1-Pad1)"}


def test_the_board_takes_the_schematics_auto_name_copper_and_zone_with_it():
    pins = {("J8", "5"): "Net-(J8-Pin_5)", ("R1", "2"): "Net-(J8-Pin_5)",
            ("J8", "6"): "VSENSE", ("R1", "1"): "Net-(R1-Pad1)"}
    text, followed = anf.follow_auto_named_nets(_board(_NETS, _PADS), pins)
    assert followed == [{"spec_net": "Net-(J8-Pad5)", "board_net": "Net-(J8-Pin_5)",
                         "schematic_net": "Net-(J8-Pin_5)", "pads": 2}]
    assert '"Net-(J8-Pad5)"' not in text
    assert '(net 1 "Net-(J8-Pin_5)")' in text and '(net_name "Net-(J8-Pin_5)")' in text
    assert "(segment (start 0 0) (end 1 0) (net 1))" in text, "the track keeps its id"
    assert '(net 3 "Net-(R1-Pad1)")' in text, "an auto-name the schematic agrees on stays"


@pytest.mark.parametrize(("pins", "why"), [
    ({("J8", "5"): "Net-(J8-Pin_5)", ("R1", "2"): "Net-(J8-Pin_5)", ("J8", "6"): "/VSENSE",
      ("R1", "1"): "Net-(R1-Pad1)"}, None),          # control: only the auto-name moves
    ({("J8", "5"): "/Net-(J8-Pad5)", ("R1", "2"): "/Net-(J8-Pad5)"},
     "a name a LOCAL LABEL gave is the single_sheet_global_labels question"),
    ({("J8", "5"): "SENSE", ("R1", "2"): "SENSE"}, "a name somebody wrote on the sheet"),
    ({("J8", "5"): "Net-(J8-Pin_5)", ("R1", "2"): "Net-(R1-Pin_2)"}, "a split is SR-1868's"),
    ({("J8", "5"): "Net-(R1-Pad1)", ("R1", "2"): "Net-(R1-Pad1)"},
     "another board net holds that name: following would short the two"),
], ids=["control", "local_label", "authored", "split", "collision"])
def test_what_is_never_followed(pins, why):
    board = _board(_NETS, _PADS)
    text, followed = anf.follow_auto_named_nets(board, pins)
    if why is None:
        assert [f["spec_net"] for f in followed] == ["Net-(J8-Pad5)"]
        assert '(net 2 "VSENSE")' in text, "an author's name stays: /VSENSE is a finding"
    else:
        assert followed == [] and text is board, why


def test_an_author_named_board_net_is_never_renamed_whatever_the_schematic_says():
    nets = {1: "SENSE_A", 2: "VSENSE", 3: "Net-(R1-Pad1)"}
    pins = {("J8", "5"): "Net-(J8-Pin_5)", ("R1", "2"): "Net-(J8-Pin_5)"}
    board = _board(nets, _PADS)
    text, followed = anf.follow_auto_named_nets(board, pins)
    assert followed == [] and text is board


def test_two_board_nets_never_land_on_one_name():
    nets = {1: "Net-(J8-Pad5)", 2: "Net-(J8-Pad6)", 3: "Net-(R1-Pad1)"}
    pins = {("J8", "5"): "Net-(X-Pin_1)", ("R1", "2"): "Net-(X-Pin_1)",
            ("J8", "6"): "Net-(X-Pin_1)"}
    board = _board(nets, _PADS)
    assert anf.follow_auto_named_nets(board, pins) == (board, [])


def test_a_slash_in_the_pin_name_is_stored_the_way_kicad_stores_it():
    """The XML netlist un-escapes; KiCad compares ``{slash}`` (SR-2582)."""
    pins = {("J8", "5"): "Net-(J4-SWCLK/TCK)", ("R1", "2"): "Net-(J4-SWCLK/TCK)"}
    text, followed = anf.follow_auto_named_nets(_board(_NETS, _PADS), pins)
    assert followed[0]["board_net"] == "Net-(J4-SWCLK{slash}TCK)"
    assert followed[0]["schematic_net"] == "Net-(J4-SWCLK/TCK)"
    assert '(net 1 "Net-(J4-SWCLK{slash}TCK)")' in text
    assert anf.as_followed(pins, followed)[("J8", "5")] == "Net-(J4-SWCLK{slash}TCK)"


def test_the_builds_own_rule_files_follow_a_quoted_name(tmp_path):
    pcb = tmp_path / "p.kicad_pcb"
    (tmp_path / "p.kicad_pro").write_text(json.dumps({"net_settings": {"netclass_patterns": [
        {"netclass": "Sense", "pattern": "Net-(J8-Pad5)"},
        {"netclass": "Sense", "pattern": "Net-(J8-*"}]}}))
    (tmp_path / "p.kicad_dru").write_text("(rule r (condition \"A.NetName == 'Net-(J8-Pad5)'\"))\n")
    followed = [{"spec_net": "Net-(J8-Pad5)", "board_net": "Net-(J8-Pin_5)",
                 "schematic_net": "Net-(J8-Pin_5)", "pads": 2}]
    assert anf.follow_in_sidecars(pcb, followed) == ["p.kicad_pro", "p.kicad_dru"]
    settings = json.loads((tmp_path / "p.kicad_pro").read_text())["net_settings"]
    assert [p["pattern"] for p in settings["netclass_patterns"]] == ["Net-(J8-Pin_5)", "Net-(J8-*"]
    assert "'Net-(J8-Pin_5)'" in (tmp_path / "p.kicad_dru").read_text()
    assert anf.follow_in_sidecars(pcb, followed) == [], "a second pass has nothing to do"


@pytest.mark.parametrize(("name", "auto"), [
    ("Net-(J8-Pad5)", True), ("Net-(U1-SW)", True), ("Net-(J8-Pin_5)", True),
    ("Net-(J1-D+-PadA6)", True), ("VIN", False), ("/Net-(J8-Pad5)", False),
    ("unconnected-(U1-NC-Pad7)", False), ("Net-", False), ("", False),
])
def test_what_counts_as_an_auto_name(name, auto):
    """Both sides of the rule — the pass and the board — give the one answer."""
    assert anf.is_auto_name(name) is auto
    assert bool(ogl._AUTO_NAME.match(name)) is auto


# --- through the build ---------------------------------------------------------------

def _flasher(rename: dict) -> dict:
    """flasher_astable (six signal nets drawn as bare wire, SR-1797) with some renamed."""
    spec = json.loads((REF / "flasher_astable" / "spec.json").read_text())
    for net in spec["nets"]:
        net["name"] = rename.get(net["name"], net["name"])
    return spec


def _searched(*args, **kw):
    """A build whose sheet the search engine draws: the flag pass is its own, and a sheet of
    the rule layout (#366) has no flags."""
    from kicad_mcp.authoring.project_builder import build_project
    return build_project(*args, sheet_layout="search", **kw)


def _no_place_for(monkeypatch, *names):
    """Make the cheapest place of each of ``names`` cost one SOFT, through the real rule."""
    real = ogl._stands_alone

    def costly(name, added, best, cur, guarded, report):
        if name in names:
            best = ((cur[0], cur[1], cur[2] + 1, cur[3]), best[1])
        return real(name, added, best, cur, guarded, report)
    monkeypatch.setattr(ogl, "_stands_alone", costly)


def _parity_conflicts(pcb: str, tmp: Path) -> list:
    from kicad_mcp.cli import KiCadCli
    rep = KiCadCli().drc(Path(pcb), report_path=tmp / "parity.json",
                         schematic_parity=True).report or {}
    return [i for i in rep.get("schematic_parity") or [] if i["type"] == "net_conflict"]


@needs_cli
def test_the_build_follows_the_unflagged_net_and_says_so(tmp_path, monkeypatch):
    from kicad_mcp.authoring.pcb.schematic_parity_sync import read_board_pad_nets
    spec = _flasher({"B1": "Net-(Q1-Pad2)", "B2": "Net-(Q2-Pad2)"})
    b1 = next(n for n in spec["nets"] if n["name"] == "Net-(Q1-Pad2)")
    pins = [tuple(map(str, node)) for node in b1["nodes"]]
    _no_place_for(monkeypatch, "Net-(Q1-Pad2)", "COL1")     # one auto-named, one authored
    res = _searched(spec, str(tmp_path), project_name="f", place_board=True)

    one = res["one_global_label"]
    assert [u["net"] for u in one["unflagged_auto_named"]] == ["Net-(Q1-Pad2)"]
    assert "Net-(Q1-Pad2)" not in one["promoted"]
    assert "COL1" in one["added"], "an author-named net is flagged at whatever it costs"
    assert "Net-(Q2-Pad2)" in one["added"], "an auto-named net with a free place is flagged"
    sch = Path(res["files"]["sch"]).read_text()
    assert '(global_label "Net-(Q1-Pad2)"' not in sch and '(global_label "Net-(Q2-Pad2)"' in sch

    rep = res["netlist_partition"]
    followed = rep["auto_names_followed"]
    assert [f["spec_net"] for f in followed] == ["Net-(Q1-Pad2)"]
    kicads = followed[0]["board_net"]
    assert anf.is_auto_name(kicads) and kicads != "Net-(Q1-Pad2)"
    assert followed[0]["pads"] == len(pins)
    assert res["schematic_sync"]["auto_names_followed"] == followed
    assert rep["ok"] is True and rep["renamed"] == [] and not rep["merged"] and not rep["split"]
    assert not [w for w in res["warnings"] if "net name" in w]

    pads = read_board_pad_nets(Path(res["files"]["pcb"]).read_text())
    assert {n for pin in pins for n in pads[pin]} == {kicads}
    assert '"Net-(Q1-Pad2)"' not in Path(res["files"]["pcb"]).read_text()
    assert {n for pin, names in pads.items() for n in names} >= {"COL1", "Net-(Q2-Pad2)"}
    assert _parity_conflicts(res["files"]["pcb"], tmp_path) == []


@needs_cli
def test_a_second_build_over_the_first_gives_the_same_files(tmp_path, monkeypatch):
    """The lock file's edit-preservation path: the rebuild re-reads the first build's
    sheet, and the board must not flip between the two names."""
    spec = _flasher({"B1": "Net-(Q1-Pad2)"})
    _no_place_for(monkeypatch, "Net-(Q1-Pad2)")
    first = _searched(spec, str(tmp_path), project_name="f", place_board=True)
    files = {k: Path(first["files"][k]).read_text() for k in ("sch", "pcb", "lock")}
    second = _searched(spec, str(tmp_path), project_name="f", place_board=True)
    assert second["netlist_partition"]["auto_names_followed"] == \
        first["netlist_partition"]["auto_names_followed"]
    assert second["netlist_partition"]["ok"] is True
    for k, text in files.items():
        assert Path(second["files"][k]).read_text() == text, k


@needs_cli
def test_a_reused_schematic_is_followed_without_the_promotion_report(tmp_path, monkeypatch):
    """``reuse_schematic`` runs no promotion, so there is no ``unflagged_auto_named`` to
    read: the rule is read off the two files."""
    spec = _flasher({"B1": "Net-(Q1-Pad2)"})
    _no_place_for(monkeypatch, "Net-(Q1-Pad2)")
    first = _searched(spec, str(tmp_path), project_name="f", place_board=True)
    again = _searched(spec, str(tmp_path), project_name="f", place_board=True,
                          reuse_schematic=True)
    assert again["schematic_reused"]["schematic_reused"] is True
    assert "one_global_label" not in again
    rep = again["netlist_partition"]
    assert rep["auto_names_followed"] == first["netlist_partition"]["auto_names_followed"]
    assert rep["ok"] is True and rep["renamed"] == []


@needs_cli
def test_a_build_with_no_auto_named_net_reports_nothing_followed(tmp_path):
    res = _searched(_flasher({}), str(tmp_path), project_name="f", place_board=True)
    assert res["one_global_label"]["unflagged_auto_named"] == []
    assert "auto_names_followed" not in res["netlist_partition"]
    assert "auto_names_followed" not in res["schematic_sync"]
    assert res["netlist_partition"]["ok"] is True


def test_an_isolation_class_is_looked_for_under_the_name_the_board_carries(tmp_path):
    """The SR-750 emit proof reads the project file back by net name; a followed net is
    there under KiCad's name, and that must not read as a dropped domain."""
    from types import SimpleNamespace

    from kicad_mcp.authoring.isolation_rules import verify_isolation_emitted
    pro = tmp_path / "p.kicad_pro"
    pro.write_text(json.dumps({"net_settings": {
        "classes": [{"name": "ISO_SELV"}],
        "netclass_patterns": [{"netclass": "ISO_SELV", "pattern": "Net-(J8-Pin_5)"}]}}))
    ruleset = SimpleNamespace(rules=[], rule_names=[], netclasses={"selv": "ISO_SELV"},
                              net_netclass={"Net-(J8-Pad5)": "ISO_SELV"})
    with pytest.raises(ValueError, match="not assigned to isolation class"):
        verify_isolation_emitted(ruleset, dru_path=None, pro_path=pro)
    got = verify_isolation_emitted(ruleset, dru_path=None, pro_path=pro,
                                   board_names={"Net-(J8-Pad5)": "Net-(J8-Pin_5)"})
    assert got["verified"] is True
