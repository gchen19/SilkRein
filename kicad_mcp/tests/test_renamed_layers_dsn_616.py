"""#616 — a renamed copper layer is limited, walled and wired like any other.

KiCad's board file calls a layer by its canonical name (``In1.Cu``) and keeps the
designer's name beside it: ``(4 "In1.Cu" power "GND")``. pcbnew's DSN export writes
the designer's name, quoted when it has a space. Code that looked for the canonical
name in the DSN found nothing and said nothing: no ``use_layer`` limit was written,
a routing intent's layer was "not a copper layer of this board", a fixed wire named
a layer the DSN does not have, and the result still read ``restricted: true``.

The DSN export runs for real; only the last test routes (``@freerouting``).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from silkroute.route.autorouter import dsn as dsn_mod
from silkroute.route.autorouter import external, orchestrator
from silkroute.route.autorouter import plane_layers as pl
from silkroute.route.autorouter.dsn_si import (
    FixedWire,
    augment_dsn_text,
    rewrite_board_keepouts,
)
from silkroute.route.intent import RoutingIntent, intent_from_dict
from silkroute.route.intent_dsn import compile_intent_dsn, intent_dsn_active, read_intent_dsn
from test_plane_layers_1824 import PLANES, CapturingBackend, _four_layer
from test_plane_tap_1906 import DSN as TAP_DSN

CANON = ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
INNER = ["In1.Cu", "In2.Cu"]
#: User names as pcbnew hands them over; the last two need quotes in a DSN.
DOTTED = {"In1.Cu": "In1.Cu.GND", "In2.Cu": "In2.Cu.VCC"}
SPACED = {"F.Cu": "Top", "In1.Cu": "GND plane", "In2.Cu": "PWR (3V3)", "B.Cu": "Bottom side"}
SWAPPED = {"In1.Cu": "In2.Cu", "In2.Cu": "In1.Cu"}
RENAMES = pytest.mark.parametrize("names", [DOTTED, SPACED, SWAPPED],
                                  ids=["dotted", "spaced", "swapped"])


def _as_named(text: str, names: dict[str, str]) -> str:
    """A canonical DSN as pcbnew writes it for the renamed board."""
    def tok(m: re.Match) -> str:
        user = names.get(m.group(0), m.group(0))
        return f'"{user}"' if re.search(r"[\s()]", user) else user
    return re.sub(r"\b(?:F|B|In[12])\.Cu\b", tok, text)


def _rename(pcb: Path, names: dict[str, str]) -> Path:
    text = pcb.read_text()
    for name, user in names.items():
        text, n = re.subn(rf'(\(\d+ "{re.escape(name)}" \w+)\)', rf'\1 "{user}")', text)
        assert n == 1
    pcb.write_text(text)
    return pcb


@pytest.fixture
def no_ses_import(monkeypatch):
    monkeypatch.setattr(dsn_mod, "import_ses", lambda pcb_in, ses, pcb_out=None: {"ok": True})


# --------------------------------------------------------------- the plane limit

@RENAMES
@pytest.mark.parametrize("in1", ["signal", "power"])
def test_a_renamed_board_gets_the_limits_of_the_unrenamed_one(tmp_path, names, in1):
    plain, named = tmp_path / "plain.dsn", tmp_path / "named.dsn"
    plain.write_text(TAP_DSN % {"in1": in1})
    named.write_text(_as_named(plain.read_text(), names))
    want = pl.restrict_dsn_plane_layers(plain, INNER)
    got = pl.restrict_dsn_plane_layers(named, INNER, names=names)
    assert want["restricted"] is True and want["layers"] == INNER
    assert got == want                                            # canonical names
    assert named.read_text() == _as_named(plain.read_text(), names)


def test_an_empty_name_map_writes_the_same_bytes_as_none(tmp_path):
    a, b = tmp_path / "a.dsn", tmp_path / "b.dsn"
    for p in (a, b):
        p.write_text(TAP_DSN % {"in1": "signal"})
    assert pl.restrict_dsn_plane_layers(a, INNER) == pl.restrict_dsn_plane_layers(
        b, INNER, names={})
    assert a.read_bytes() == b.read_bytes()


@RENAMES
def test_autoroute_limits_a_renamed_board_as_the_unrenamed_one(tmp_path, no_ses_import, names):
    """The whole path: pcbnew's own export, the edge keep-out bands, the limit."""
    dsns, reports = [], []
    for sub, rename in (("plain", {}), ("named", names)):
        (tmp_path / sub).mkdir()
        board = _rename(_four_layer(tmp_path / sub / "b.kicad_pcb", zones=PLANES), rename)
        backend = CapturingBackend()
        r = orchestrator.autoroute(board, backend, verify=False, board_edge_clearance_mm=0.5)
        assert r["ok"] is True
        dsns.append(backend.dsns[0].split("\n", 1)[1])         # line 1 is a temp path
        reports.append(r["plane_layers"])
    assert "(use_layer F.Cu B.Cu)" in dsns[0] and '(keepout "edge_clearance' in dsns[0]
    assert dsns[1] == _as_named(dsns[0], names)
    assert reports[0] == reports[1] and reports[1]["restricted"] is True


def test_a_layer_the_dsn_does_not_have_is_not_reported_restricted(tmp_path):
    p = tmp_path / "b.dsn"
    p.write_text(_as_named(TAP_DSN % {"in1": "signal"}, DOTTED))
    rep = pl.restrict_dsn_plane_layers(p, INNER)                  # the names not passed
    assert rep["layers"] == [] and rep["restricted"] is False
    assert "In1.Cu, In2.Cu" in rep["unrestricted_reason"]


def test_the_result_says_so_when_the_limit_was_not_written(
        tmp_path, no_ses_import, monkeypatch):
    monkeypatch.setattr(pl, "board_layer_names", lambda pcb: {})
    board = _rename(_four_layer(tmp_path / "b.kicad_pcb", zones=PLANES), DOTTED)
    rep = orchestrator.autoroute(board, CapturingBackend(), verify=False)["plane_layers"]
    assert rep["layers"] == INNER and rep["restricted"] is False
    assert "no layer for In1.Cu, In2.Cu" in rep["unrestricted_reason"]


def test_a_class_that_already_names_a_plane_layer_is_not_restricted(tmp_path):
    """An intent's ``restrict_layers`` onto a plane is obeyed, and reported."""
    p = tmp_path / "b.dsn"
    text = (TAP_DSN % {"in1": "signal"}).replace(
        "(class z_RF RF\n  (circuit (use_via v))",
        "(class z_RF RF\n  (circuit (use_via v) (use_layer F.Cu In1.Cu))")
    p.write_text(text)
    rep = pl.restrict_dsn_plane_layers(p, INNER)
    assert rep["classes"]["z_RF"] == ["F.Cu", "In1.Cu"]
    assert rep["restricted"] is False and "z_RF" in rep["unrestricted_reason"]
    p.write_text(text.replace("(use_layer F.Cu In1.Cu)", "(use_layer F.Cu)"))
    assert pl.restrict_dsn_plane_layers(p, INNER)["restricted"] is True


def test_every_stage_must_have_been_restricted():
    held = {"layers": INNER, "restricted": True}
    free = {"layers": INNER, "restricted": False, "unrestricted_reason": "why"}
    assert pl.stages_verdict(held, None, held) == {"restricted": True}
    assert pl.stages_verdict(free, held) == {"restricted": False, "unrestricted_reason": "why"}
    assert pl.stages_verdict({"layers": [], "restricted": False}) == {"restricted": True}


# ------------------------------------------------- Topola's hooks take it out again

def test_topola_removes_the_limit_and_the_report_says_so(tmp_path):
    p = tmp_path / "b.dsn"
    p.write_text(_as_named(TAP_DSN % {"in1": "signal"}, SPACED))
    limit = pl.restrict_dsn_plane_layers(p, INNER, names=SPACED)
    assert limit["restricted"] is True
    prepared = external._topola_prepare(p, tmp_path, {})
    text = Path(prepared["input"]).read_text()
    assert '(use_layer Top "PWR (3V3)" "Bottom side")' in p.read_text()
    assert "(use_layer" not in text and pl._blocks(text, "pcb") == [text.rstrip()]
    verdict = pl.dsn_limit_verdict(limit, {"prepared": prepared})
    assert verdict["restricted"] is False and "use_layer" in verdict["unrestricted_reason"]
    assert pl.dsn_limit_verdict(limit, {})["restricted"] is True


def test_topola_is_given_a_quoted_layer_by_its_name():
    text = _as_named(TAP_DSN % {"in1": "signal"}, SPACED).replace(
        "(network", "(network\n    (net A (pins R1-1))", 1)
    (sel, _), = (c["MultilayerAutoroute"] for c in external.topola_command(text)["done"])
    assert [s["layer"] for s in sel] == list(SPACED.values())
    wire = '(wire (path "GND plane" 0  1 2  3 4))'
    assert external._ZERO_WIRE.sub("", wire) == ""
    assert external._ZERO_WIRE.sub("", wire.replace('" 0', '" 200')) != ""


# ------------------------------------------------------------- the routing intent

INTENT = {
    "net_classes": [{"name": "pwr", "nets": ["A"], "track_width_mm": 0.5,
                     "via_diameter_mm": 0.8, "via_drill_mm": 0.4,
                     "preferred_layers": ["In2.Cu", "B.Cu"], "restrict_layers": True}],
    "keepouts": [{"name": "one", "layer": "In1.Cu",
                  "polygon_mm": [[1, 1], [2, 1], [2, 2]], "hard": True},
                 {"name": "all", "layer": "*",
                  "polygon_mm": [[3, 1], [4, 1], [4, 2]], "hard": True}],
}
INTENT_DSN = (TAP_DSN % {"in1": "signal"}).replace(
    "  (network", "  (library\n  )\n  (network\n    (net A (pins R1-1))", 1)


def _intent() -> RoutingIntent:
    return intent_from_dict(INTENT)


@RENAMES
def test_an_intent_lands_on_a_renamed_layer(names):
    plain, ign_plain = compile_intent_dsn(_intent(), INTENT_DSN)
    named, ign = compile_intent_dsn(_intent(), _as_named(INTENT_DSN, names), names)
    assert ign == ign_plain and not [i for i in ign if "not a copper layer" in str(i)]
    assert named.text == _as_named(plain.text, names)
    assert named.applied == plain.applied                         # canonical names
    back = read_intent_dsn(named.text, names)
    assert back == read_intent_dsn(plain.text)
    assert back["classes"]["intent_pwr"]["use_layer"] == ["In2.Cu", "B.Cu"]
    assert list(back["keepouts"]["one"]) == ["In1.Cu"]
    assert list(back["keepouts"]["all"]) == list(CANON)
    assert back["padstacks"]["Via[0-3]_800:400_um"] == pytest.approx(0.8)


def test_the_export_hook_passes_the_board_s_names(tmp_path, no_ses_import):
    board = _rename(_four_layer(tmp_path / "b.kicad_pcb", zones=PLANES), SPACED)
    it = intent_from_dict({"net_classes": [{"name": "x", "nets": ["VOUT"], "restrict_layers": True,
                                        "preferred_layers": ["B.Cu"]}]})
    backend = CapturingBackend()
    with intent_dsn_active(it) as log:
        orchestrator.autoroute(board, backend, verify=False)
    assert log[0]["ignored"] == []
    assert log[0]["read_back"]["intent_x"]["use_layer"] == ["B.Cu"]
    assert '(use_layer "Bottom side")' in backend.dsns[0]


# ---------------------------------------- fixed wiring, keep-outs, via hole guards

AUG_DSN = INTENT_DSN.rstrip()[:-1] + "  (wiring\n  )\n)\n"


@RENAMES
def test_fixed_wires_and_keepouts_name_the_dsn_s_layers(names):
    args = {"fixed_wires": [FixedWire(net="A", layer="In1.Cu", width_mm=0.2,
                                      points=[(1, 1), (2, 1)])],
            "keepout_areas": [{"name": "k", "polygon": [(0, 0), (1, 0), (1, 1)]}]}
    plain = augment_dsn_text(AUG_DSN, **args)
    named = augment_dsn_text(_as_named(AUG_DSN, names), **args, layer_names=names)
    assert "(wire (path In1.Cu 200 " in plain and plain.count('(keepout "k"') == 4
    assert named == _as_named(plain, names)


def test_autoroute_puts_a_fixed_wire_on_the_renamed_layer(tmp_path, no_ses_import):
    board = _rename(_four_layer(tmp_path / "b.kicad_pcb", zones=PLANES), SPACED)
    backend = CapturingBackend()
    orchestrator.autoroute(board, backend, verify=False, fixed_wires=[
        FixedWire(net="GND", layer="In1.Cu", width_mm=0.2, points=[(90, 40), (95, 40)])])
    assert '(wire (path "GND plane" 200 ' in backend.dsns[0]


def test_a_board_keepout_on_a_quoted_layer_is_carved():
    text = ('(pcb x\n  (resolution um 10)\n  (keepout "" (polygon "GND plane" 0  '
            "0 0  10000 0  10000 -10000  0 -10000  0 0))\n)\n")
    out, applied = rewrite_board_keepouts(text, [
        {"name": "ant", "rect_mm": [0, 0, 10, 10], "allow_windows_mm": [[4, 0, 6, 10]]}])
    assert [a["layer"] for a in applied] == ["GND plane"]
    assert out.count('(keepout "ant" (polygon "GND plane" 0') == 2


@pytest.mark.parametrize("guard", [
    lambda p: dsn_mod.guard_dsn_via_hole_clearances(p, hole_clearance_um=250.0),
    lambda p: dsn_mod.guard_dsn_hole_to_hole(p, hole_to_hole_um=500.0)])
def test_the_via_hole_guards_reach_a_quoted_layer(tmp_path, guard):
    text = ('(padstack "Via[0-1]_300:150_um"\n'
            '      (shape (circle F.Cu 300))\n      (shape (circle In1.Cu 300))\n'
            "      (attach off)\n    )\n(rule (clearance 150))\n")
    plain, named = tmp_path / "plain.dsn", tmp_path / "named.dsn"
    plain.write_text(text)
    named.write_text(_as_named(text, SPACED))
    assert guard(plain) == {**guard(named), "path": str(plain)}
    assert "300))" not in plain.read_text()
    assert named.read_text() == _as_named(plain.read_text(), SPACED)


# ----------------------------------------------------------------- the real router

#: SIG's two through-hole pads with a wall between them on both outer layers: the
#: only way across is a plane layer.
def _walled_board(dst: Path) -> Path:
    text = _rename(_four_layer(dst, zones=PLANES), SPACED).read_text()
    pads = "".join(
        f'\t(footprint "t:P{i}"\n\t\t(layer "F.Cu")\n\t\t(at {x} 65)\n'
        f'\t\t(property "Reference" "P{i}" (at 0 0 0) (layer "F.SilkS"))\n'
        '\t\t(pad "1" thru_hole circle (at 0 0) (size 1.6 1.6) (drill 0.8)'
        ' (layers "*.Cu") (net "SIG"))\n\t)\n' for i, x in ((1, 85), (2, 115)))
    wall = ('\t(zone\n\t\t(net 0)\n\t\t(net_name "")\n\t\t(layers "F.Cu" "B.Cu")\n'
            "\t\t(hatch edge 0.5)\n\t\t(connect_pads (clearance 0))\n\t\t(min_thickness 0.25)\n"
            "\t\t(keepout (tracks not_allowed) (vias not_allowed) (pads allowed)"
            " (copperpour allowed) (footprints allowed))\n\t\t(fill)\n"
            "\t\t(polygon (pts (xy 105 30) (xy 107 30) (xy 107 70) (xy 105 70)))\n\t)\n")
    dst.write_text(text[:text.rstrip().rfind(")")] + pads + wall + ")\n")
    return dst


@pytest.mark.freerouting
@pytest.mark.parametrize("allow", [False, True])
def test_freerouting_stays_off_a_renamed_plane(tmp_path, allow):
    """The jar reads the quoted ``use_layer`` and obeys it: SIG stays open rather
    than cross a plane, and crosses one when the caller opts in (the control)."""
    from silkroute.route.autorouter.base import get_backend
    backend = get_backend("freerouting")
    ok, why = backend.available()
    if not ok:
        pytest.skip(why)
    board = _walled_board(tmp_path / "b.kicad_pcb")
    r = orchestrator.autoroute(board, backend, verify=False, timeout_s=120,
                               allow_plane_layer_routing=allow)
    assert r["ok"] is True, r
    rep = r["plane_layers"]
    assert rep["restricted"] is (not allow)
    assert (rep["signal_segments_on_plane_layers"] > 0) is allow
