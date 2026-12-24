"""#661 — zones that share an id make KiCad 10's zone filler wait forever.

Two overlapping zones on different nets, of equal priority and with one id (``tstamp
0`` on KiCad 4 and 5 boards), are enough. Every path that refills hands kicad-cli a
board with an id on each zone; only a refill that saves the board writes them, and it
says so.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import uuid
import warnings
from pathlib import Path

import pytest
from silkrein.core import drc_canon_shim, zone_ids
from silkrein.core.cli import CliResult, KiCadCli
from silkrein.core.drc import run_drc, run_refill_zones

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

NIL = "00000000-0000-0000-0000-000000000000"
REAL = "22222222-2222-4222-8222-222222222222"
_HEAD = '''(kicad_pcb
\t(version 20241229)
\t(generator "pcbnew")
\t(general (thickness 1.6))
\t(paper "A4")
\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
\t(net 0 "")
\t(net 1 "A")
\t(net 2 "B")
\t(gr_rect (start 0 0) (end 40 40) (stroke (width 0.1) (type solid)) (fill no) (layer "Edge.Cuts"))
'''


def _zone(net: int, lo: int, hi: int, ident: str) -> str:
    return f'''\t(zone
\t\t(net {net})
\t\t(net_name "{'AB'[net - 1]}")
\t\t(layer "F.Cu")
\t\t{ident}
\t\t(hatch edge 0.5)
\t\t(connect_pads (clearance 0.2))
\t\t(min_thickness 0.2)
\t\t(fill yes (thermal_gap 0.3) (thermal_bridge_width 0.3))
\t\t(polygon (pts (xy {lo} {lo}) (xy {hi} {lo}) (xy {hi} {hi}) (xy {lo} {hi})))
\t)
'''


def _board(tmp_path: Path, ident: str = f'(uuid "{NIL}")') -> Path:
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_HEAD + _zone(1, 2, 20, ident) + _zone(2, 10, 30, ident) + ")\n")
    pcb.with_suffix(".kicad_pro").write_text("{}")
    return pcb


@pytest.fixture
def cli(monkeypatch) -> KiCadCli:
    """kicad-cli under a time limit: a hang fails the test instead of holding it."""
    monkeypatch.setenv("KICAD_MCP_CLI_TIMEOUT_S", "30")
    return KiCadCli()


# --- the text repair --------------------------------------------------------

@pytest.mark.parametrize("ident", [f'(uuid "{NIL}")', f"(tstamp {NIL})", "(tstamp 0)",
                                   "(tstamp 00000000)"])
def test_every_zone_with_the_zero_id_gets_its_own(ident):
    text = _zone(1, 2, 20, ident) + _zone(2, 10, 30, ident)
    out, new_ids = zone_ids.renumber_text(text)
    assert set(new_ids.values()) == {NIL} and len(new_ids) == 2
    assert all(out.count(new) == 1 and uuid.UUID(new) for new in new_ids)
    back = out
    for new in new_ids:
        back = back.replace(new, ident.split()[1].strip('")'))
    assert back == text                                       # nothing else moved
    assert zone_ids.renumber_text(out) == (out, {})
    assert zone_ids.renumber_text(text) == (out, new_ids)     # the same ids every time


def test_the_first_zone_keeps_a_real_shared_id():
    zone = _zone(1, 2, 20, f'(uuid "{REAL}")')
    out, new_ids = zone_ids.renumber_text(zone + _zone(2, 9, 30, f'(tstamp {REAL.upper()})'))
    assert list(new_ids.values()) == [REAL] and out.startswith(zone)


@pytest.mark.parametrize("text", [
    _zone(1, 2, 20, f'(uuid "{NIL}")') + _zone(2, 9, 30, f'(uuid "{REAL}")'),    # one zero id
    _zone(1, 2, 20, "") + _zone(2, 9, 30, ""),                       # KiCad gives each its own
    f'(zone (name "(uuid 0)")) (zone (name "(uuid 0)")) (via (uuid "{NIL}"))',
    '(gr_text "(zone (uuid 0)") (gr_text "(zone (uuid 0)")',
    '(zone (x (uuid 0))) (zone (x (uuid 0)))',                       # not the zone's own id
])
def test_text_with_no_shared_zone_id_is_untouched(text):
    assert zone_ids.renumber_text(text) == (text, {})


def test_a_footprint_zone_counts_and_the_id_may_follow_the_outline():
    text = ('(footprint "x" (zone (polygon (pts (xy 0 0))) (uuid 0))) '
            '(zone (polygon (pts (xy 0 0))) (tstamp 0))')
    assert len(zone_ids.renumber_text(text)[1]) == 2


def test_line_ends_and_odd_bytes_survive(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    raw = b'(title "\xff")\r\n(zone (uuid 0))\r\n(zone (uuid 0))\r\n'
    pcb.write_bytes(raw)
    new = list(zone_ids.renumber(pcb))
    got = pcb.read_bytes()
    for n in new:
        got = got.replace(n.encode(), b"0")
    assert len(new) == 2 and got == raw


# --- what each caller hands kicad-cli (no KiCad needed) ----------------------

def _fake_run(monkeypatch, rc: int = 0) -> list[str]:
    seen: list[str] = []

    def run(self, *args):
        seen.extend(Path(a).read_text() for a in args if a.endswith(".kicad_pcb"))
        return CliResult(returncode=rc, stdout="", stderr="", command=list(args))
    monkeypatch.setattr(KiCadCli, "_run", run)
    return seen


def test_a_failed_refill_puts_the_file_back(tmp_path, monkeypatch):
    pcb = _board(tmp_path)
    before = pcb.read_bytes()
    seen = _fake_run(monkeypatch, rc=124)
    with warnings.catch_warnings():
        warnings.simplefilter("error")                        # nothing changed: no warning
        res = run_refill_zones(pcb, cli=KiCadCli(binary="kicad-cli"))
    assert NIL not in seen[0] and pcb.read_bytes() == before
    assert res.zone_ids["board_changed"] is False


def test_a_plot_of_the_stored_fill_reads_the_board_itself(tmp_path, monkeypatch):
    pcb = _board(tmp_path)
    seen = _fake_run(monkeypatch)
    res = KiCadCli(binary="kicad-cli").export_gerbers(pcb, tmp_path / "g", check_zones=False)
    assert seen == [pcb.read_text()] and res.zone_ids is None


def test_a_tool_result_says_the_routed_board_has_new_ids(tmp_path):
    from silkrein.server.tools.routing import _record_origin
    pcb = _board(tmp_path)
    routed = tmp_path / "b.routed.kicad_pcb"
    shutil.copyfile(pcb, routed)
    assert "zone_ids" not in _record_origin({"pcb_out": str(routed)}, pcb)
    zone_ids.renumber(routed)
    res = {"pcb_out": str(routed)}
    for _ in range(2):                                        # a nested route says it once
        _record_origin(res, pcb)
    assert res["zone_ids"] == {"renumbered": 2, "board_changed": True}
    assert len(res["warnings"]) == 1 and "2 zone(s) shared an id" in res["warnings"][0]


def test_the_antenna_keepout_result_says_it_too(tmp_path, monkeypatch):
    from silkrein.authoring.authoring import antenna_keepout as ak
    rec = {"refilled": True, "zone_ids": {"renumbered": 2, "board_changed": True}}
    monkeypatch.setattr(ak, "_refill_output", lambda *_a: rec)
    said = ak._apply_refill({}, tmp_path / "i.kicad_pcb", tmp_path / "o.kicad_pcb", [], refill=True)
    assert len(said) == 1 and said[0].startswith("o.kicad_pcb: 2 zone(s) shared an id")


# --- with KiCad --------------------------------------------------------------

@needs_cli
@pytest.mark.parametrize("ident", [f'(uuid "{NIL}")', "(tstamp 0)", f'(uuid "{REAL}")'])
def test_a_refill_finishes_fills_both_zones_and_says_what_it_changed(tmp_path, cli, ident):
    pcb = _board(tmp_path, ident)
    with pytest.warns(UserWarning, match="shared an id"):
        res = run_refill_zones(pcb, cli=cli)
    assert res.ok, res.stderr
    assert res.zone_ids["board_changed"] and res.to_dict()["zone_ids"] == res.zone_ids
    text = pcb.read_text()
    assert text.count("(filled_polygon") == 2
    assert zone_ids.shared_zone_ids(pcb) == 0
    if "uuid" in ident:                  # (the fill comparison reads no ``tstamp`` ids)
        assert res.zone_fills["zones"] == 2                   # paired up, none "only after"
    again = run_refill_zones(pcb, cli=cli)
    assert again.ok and again.zone_ids is None


@needs_cli
def test_a_refilling_drc_finishes_and_leaves_the_board_alone(tmp_path, cli):
    pcb = _board(tmp_path)
    before = pcb.read_bytes()
    res = run_drc(pcb, cli=cli, schematic_parity=False, refill_zones=True)
    assert res.ok and res.report is not None, res.stderr
    assert pcb.read_bytes() == before
    assert res.zone_ids == {"renumbered": 2, "shared_ids": [NIL], "board_changed": False}
    on_disk = json.loads(pcb.with_suffix(".drc.json").read_text())
    named = {i["uuid"] for v in on_disk["violations"] for i in v["items"]
             if i["description"].startswith("Zone")}
    assert named == {NIL}                                     # the board's id, not the copy's
    assert on_disk["source"] == pcb.name


@needs_cli
def test_that_drc_still_checks_parity(tmp_path, cli):
    pcb = _board(tmp_path)
    pcb.write_text(pcb.read_text()[:-2] + '''\t(footprint "x:y"
\t\t(layer "F.Cu")
\t\t(uuid "33333333-3333-4333-8333-333333333333")
\t\t(at 35 35)
\t\t(property "Reference" "R9" (at 0 0) (layer "F.SilkS"))
\t)
)
''')
    pcb.with_suffix(".kicad_sch").write_text(
        '(kicad_sch (version 20250114) (generator "eeschema") '
        '(uuid "44444444-4444-4444-8444-444444444444") (paper "A4") (lib_symbols) '
        '(sheet_instances (path "/" (page "1"))))\n')
    res = run_drc(pcb, cli=cli, refill_zones=True)
    assert res.zone_ids and "extra_footprint" in {
        v["type"] for v in res.report["schematic_parity"]}


@needs_cli
def test_a_plot_time_refill_finishes_and_leaves_the_board_alone(tmp_path, cli):
    pcb = _board(tmp_path)
    before = pcb.read_bytes()
    res = cli.export_gerbers(pcb, tmp_path / "g")
    assert res.ok, res.stderr
    assert pcb.read_bytes() == before and res.legacy_npth is None
    assert res.zone_ids["board_changed"] is False
    assert "G36*" in next(p for p in res.artifacts if "F_Cu" in p.name).read_text()


@needs_cli
def test_the_shim_krt_calls_finishes_too(tmp_path):
    pcb = _board(tmp_path)
    before, out = pcb.read_bytes(), tmp_path / "o.json"
    root = str(Path(drc_canon_shim.__file__).parents[2])
    code = (f"import sys; sys.path.insert(0, {root!r}); from silkrein.core.drc_canon_shim "
            "import main; sys.exit(main(sys.argv[1:]))")
    run = subprocess.run([sys.executable, "-c", code, "pcb", "drc", str(pcb), "--format", "json",
                          "-o", str(out), "--severity-all", "--refill-zones"],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True,
                         timeout=60, check=False)
    assert run.returncode == 0, run.stderr
    assert pcb.read_bytes() == before
    assert json.loads(out.read_text())["source"] == str(pcb)
