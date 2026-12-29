"""SR-1931 — the net readers SR-1885 / SR-1905 left behind, and ``NetsNotReadable``
at the MCP tool boundary.

Same defect, six more places. Our emitter writes a top-level ``(net N "name")``
table and refers to it by id; KiCad 10's own save writes **no table** — pads,
tracks, vias and zones carry ``(net "name")`` only. Each reader below resolved
nets through one dialect and answered wrongly, without an error, on the other:

* ``ac_pdn._discover_decoupling_caps`` — zero caps on a KiCad-10 board;
* ``autorouter.tools.delete_tracks`` — a net-filtered delete removed nothing
  and said ``ok: True``;
* ``queries.diff_boards`` — compared the raw ``(net …)`` value, so a board
  against its own re-save showed every track and via removed-and-added;
* ``residual_route.lock_routed_copper`` — the inverse: ``exclude_nets`` was
  ignored for id-only ``(net 9)`` copper, i.e. on every board WITH a table;
* ``recipes.grader._segment_net_counts`` — zero tracks on a KiCad-10 board;
* ``panelize`` — name-only nets were not renamed per copy, so KiCad joined
  every board in the panel into one net.

And the SR-1905 readers raise ``NetsNotReadable`` for a board with pads and no
named net; ``autoroute``, ``dft_coverage``, ``plan_test_points`` and
``panelize_board`` let that out of the tool as an exception.

Every test runs on SR-1905's fixture pair — one board, as our emitter wrote it
and as ``kicad-cli pcb upgrade --force`` (KiCad 10.0.0) re-saved it.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp import queries
from kicad_mcp.analysis import ac_pdn, layout_rules_impedance, pdn_parse
from kicad_mcp.analysis.layout_rules import board_keepout_dru_rules
from kicad_mcp.authoring import build_pcb, parse_spec
from kicad_mcp.authoring import panelize as panelize_fn
from kicad_mcp.authoring.recipes import grader
from kicad_mcp.autorouter import residual_route
from kicad_mcp.autorouter import tools as art
from kicad_mcp.tools import fab as fab_tools
from kicad_mcp.tools import routing as routing_tools
from tests.test_keepout_allow_nets_dsn import _spec as _keepout_spec
from tests.test_reader_net_dialects_1905 import UNREADABLE

DATA = Path(__file__).parent / "datasets" / "net_dialects_1905"
EMITTED = DATA / "boxed_pad_routed.emitted.kicad_pcb"
KICAD10 = DATA / "boxed_pad_routed.kicad10.kicad_pcb"
PAIR = pytest.mark.parametrize("pcb", [EMITTED, KICAD10], ids=["emitted", "kicad10"])
CASES = pytest.mark.parametrize("case", sorted(UNREADABLE))
_TABLE_RE = re.compile(r'^\s*\(net \d+ "', re.MULTILINE)
PANEL = {"rows": 1, "cols": 2}


def test_fixture_pair_is_one_board_in_two_dialects():
    """Guards the guard: two tabled files would pass this module on the bug."""
    assert _TABLE_RE.search(EMITTED.read_text())
    k10 = KICAD10.read_text()
    assert not _TABLE_RE.search(k10) and not re.search(r"\(net \d+\)", k10)
    assert '(net "Y")' in k10 and "(net 2)" in EMITTED.read_text()


@pytest.fixture
def unreadable(case, tmp_path) -> Path:
    p = tmp_path / f"{case}.kicad_pcb"
    p.write_text(UNREADABLE[case])
    return p


# --- 1. ac_pdn decoupling-cap discovery ------------------------------------------

def _with_a_cap(pcb: Path, tmp_path: Path) -> Path:
    """The fixture with R1 (pads on ``Z`` / ``W``) turned into a 100 nF cap."""
    text = pcb.read_text()
    assert text.count('"Reference" "R1"') == 1
    out = tmp_path / pcb.name
    out.write_text(text.replace('"Reference" "R1"', '"Reference" "C1"')
                       .replace('"Value" "1k"', '"Value" "100n"'))
    return out


@PAIR
def test_ac_pdn_discovers_the_cap_in_either_dialect(pcb, tmp_path):
    board = _with_a_cap(pcb, tmp_path)
    name_to_id = {n: i for i, n in pdn_parse._parse_pcb(board)["net_names"].items()}
    caps, warnings = ac_pdn._discover_decoupling_caps(
        board, name_to_id["Z"], {name_to_id["W"]})
    assert [c["ref"] for c in caps] == ["C1"] and not warnings
    assert caps[0]["value_f"] == pytest.approx(100e-9)


@PAIR
def test_ac_pdn_analysis_has_something_to_analyze_in_either_dialect(pcb, tmp_path):
    """The tool-level symptom: 'no decoupling caps found … nothing to analyze'."""
    res = ac_pdn.analyze_ac_pdn(_with_a_cap(pcb, tmp_path), "Z", v_ripple_v=0.05,
                                i_transient_a=1.0, return_net="W")
    assert res["ok"] is True, res.get("error")
    assert res["cap_count"] == 1


# --- 2. delete_tracks -------------------------------------------------------------

@PAIR
def test_delete_tracks_by_net_removes_that_nets_copper(pcb, tmp_path):
    out = tmp_path / "out.kicad_pcb"
    res = art.delete_tracks(pcb, out, nets=["Y"], verify=False)
    assert res["ok"] is True
    assert res["removed"] == {"segment": 2, "via": 1, "arc": 0}
    assert res["removed_by_net"] == {"Y": 3} and res["unknown_nets"] == []
    left = pdn_parse._parse_pcb(out)
    names = left["net_names"]
    assert not left["tracks"]
    assert [names[v.net_id] for v in left["vias"]] == ["Z"]


@PAIR
def test_delete_tracks_names_the_net_of_copper_removed_by_another_filter(pcb, tmp_path):
    res = art.delete_tracks(pcb, tmp_path / "out.kicad_pcb", layers=["F.Cu"],
                            verify=False)
    assert res["removed_by_net"] == {"Y": 3, "Z": 1}


@PAIR
def test_delete_tracks_still_reports_a_net_the_board_does_not_carry(pcb, tmp_path):
    res = art.delete_tracks(pcb, tmp_path / "out.kicad_pcb", nets=["NOPE", "Z"],
                            verify=False)
    assert res["ok"] is True and res["unknown_nets"] == ["NOPE"]
    assert res["removed_by_net"] == {"Z": 1} and res["warnings"]


@CASES
def test_delete_tracks_by_net_refuses_a_board_whose_nets_cannot_be_read(
        unreadable, tmp_path):
    out = tmp_path / "out.kicad_pcb"
    res = art.delete_tracks(unreadable, out, nets=["Y"], verify=False)
    assert res["ok"] is False and "could not be read" in res["error"]
    assert not out.exists()


@CASES
def test_delete_tracks_without_a_net_filter_does_not_need_readable_nets(
        unreadable, tmp_path):
    # delete_tracks takes a block at KiCad's own one-tab top-level indent.
    unreadable.write_text(unreadable.read_text().replace("  (via", "\t(via"))
    res = art.delete_tracks(unreadable, tmp_path / "out.kicad_pcb",
                            layers=["F.Cu"], verify=False)
    assert res["ok"] is True and res["total_removed"] == 1
    assert res["removed_by_net"] == {"<id 9>": 1}


# --- 3. diff_boards ---------------------------------------------------------------

def _copper_counts(diff: dict) -> dict:
    return {k: (diff[k]["added_count"], diff[k]["removed_count"])
            for k in ("tracks", "vias")}


def test_a_board_diffed_against_its_own_kicad_save_has_no_copper_changes():
    diff = queries.diff_boards(str(EMITTED), str(KICAD10))
    assert _copper_counts(diff) == {"tracks": (0, 0), "vias": (0, 0)}
    assert diff["footprints"]["moved_count"] == 0


@pytest.mark.parametrize("other", [EMITTED, KICAD10], ids=["emitted", "kicad10"])
def test_diff_boards_still_sees_a_via_that_changed_net(other, tmp_path):
    """The Z via moved onto Y — reported by NAME, against either dialect."""
    text = EMITTED.read_text()
    assert text.count("(net 3)") == 1
    moved = tmp_path / "moved.kicad_pcb"
    moved.write_text(text.replace("(net 3)", "(net 2)"))
    diff = queries.diff_boards(str(other), str(moved))
    assert _copper_counts(diff) == {"tracks": (0, 0), "vias": (1, 1)}
    assert diff["vias"]["removed"][0]["net"] == "Z"
    assert diff["vias"]["added"][0]["net"] == "Y"


def test_diff_boards_does_not_merge_two_ids_no_table_declares(tmp_path):
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    a.write_text(UNREADABLE["dangling_ids"])
    b.write_text(UNREADABLE["dangling_ids"].replace("(net 9)", "(net 8)"))
    diff = queries.diff_boards(str(a), str(b))
    assert _copper_counts(diff)["vias"] == (1, 1)
    assert diff["vias"]["added"][0]["net"] == "<id 8>"


# --- 4. lock_routed_copper --------------------------------------------------------

def _unlocked(pcb: Path, tmp_path: Path) -> Path:
    """The fixture's copper is already locked; hand the locker a fresh board."""
    text, n = re.subn(r"\n\t\t\(locked yes\)", "", pcb.read_text())
    assert n == 4
    out = tmp_path / pcb.name
    out.write_text(text)
    return out


@PAIR
def test_lock_routed_copper_leaves_an_excluded_net_unlocked(pcb, tmp_path):
    board = _unlocked(pcb, tmp_path)
    counts = residual_route.lock_routed_copper(board, exclude_nets=["y"])
    assert counts == {"segments": 0, "vias": 1, "skipped_excluded": 3, "arcs": 0}
    locked = [b for b in re.split(r"\n\t\((?=segment|via)", board.read_text())
              if "(locked yes)" in b]
    assert len(locked) == 1 and re.search(r'\(net (3|"Z")\)', locked[0])


@PAIR
def test_lock_routed_copper_locks_everything_without_an_exclusion(pcb, tmp_path):
    board = _unlocked(pcb, tmp_path)
    assert residual_route.lock_routed_copper(board) == {
        "segments": 2, "vias": 2, "skipped_excluded": 0, "arcs": 0}
    assert board.read_text().count("(locked yes)") == 4


# --- 5. recipe grader -------------------------------------------------------------

@PAIR
def test_grader_counts_the_tracks_on_each_net(pcb):
    assert grader._segment_net_counts(pcb.read_text()) == {"Y": 2}


# --- 6. panelize ------------------------------------------------------------------

def _net_refs(text: str) -> set[str]:
    """Every net NAME an item in the file refers to (table lines excluded)."""
    doc = pdn_parse._loads_board_text(text)
    id_to_name, _ = pdn_parse._net_tables(doc)
    from kicad_mcp import sexpr
    return {pdn_parse._net_name_of(node, id_to_name)
            for tag in pdn_parse._NET_BEARING_TAGS
            for node in sexpr.find_all(doc, tag)} - {""}


PER_COPY = {f"{n}_{k}" for n in ("BOXED", "Y", "Z", "W") for k in (1, 2)}


@PAIR
def test_every_copy_in_a_panel_gets_its_own_nets(pcb, tmp_path):
    out = tmp_path / "panel.kicad_pcb"
    res = panelize_fn(pcb, out, PANEL)
    assert res["ok"] is True and res["net_count"] == 9      # 2 x 4 + "no net"
    assert _net_refs(out.read_text()) == PER_COPY


@PAIR
def test_a_panel_is_written_in_its_source_boards_dialect(pcb, tmp_path):
    out = tmp_path / "panel.kicad_pcb"
    panelize_fn(pcb, out, PANEL)
    text = out.read_text()
    if pcb is EMITTED:
        assert len(re.findall(r'^\t\(net \d+ "', text, re.MULTILINE)) == 9
    else:
        assert not re.search(r"\(net \d+", text), "an id on a table-less board"


def test_panelize_refuses_copper_on_an_id_no_table_declares(tmp_path):
    src = tmp_path / "dangling.kicad_pcb"
    src.write_text(UNREADABLE["dangling_ids"])
    with pytest.raises(pdn_parse.NetsNotReadable, match="declares nowhere"):
        panelize_fn(src, tmp_path / "panel.kicad_pcb", PANEL)
    assert not (tmp_path / "panel.kicad_pcb").exists()


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
@PAIR
def test_kicad_keeps_the_copies_of_a_panel_on_separate_nets(pcb, tmp_path):
    """What KiCad itself makes of the panel: it loads (DRC runs), and its own
    re-save still has one net per copy. On the bug the KiCad-10 panel came back
    as four nets shared by both boards."""
    cli = shutil.which("kicad-cli")
    out = tmp_path / "panel.kicad_pcb"
    panelize_fn(pcb, out, PANEL)
    rep = tmp_path / "drc.json"
    run = subprocess.run([cli, "pcb", "drc", "--format", "json", "--severity-all",
                          "-o", str(rep), str(out)],
                         capture_output=True, text=True, timeout=180, check=False)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "violations" in json.loads(rep.read_text())
    subprocess.run([cli, "pcb", "upgrade", "--force", str(out)],
                   check=True, capture_output=True, timeout=180)
    assert _net_refs(out.read_text()) == PER_COPY


# --- 7. NetsNotReadable is a result at the tool boundary, not an exception --------

def _keepout_project(tmp_path: Path) -> Path:
    """A board with an ``allow_nets`` keep-out and the DRU that records it —
    the one input ``autoroute`` reads pad nets for before it routes."""
    pcb = tmp_path / "b.kicad_pcb"
    res = build_pcb(parse_spec(_keepout_spec()), pcb, generate_pours=True)
    (area,) = res["board_keepout_areas"]
    (tmp_path / "b.kicad_dru").write_text(
        "(version 1)\n" + "\n".join(board_keepout_dru_rules([area])) + "\n")
    (tmp_path / "b.kicad_pro").write_text("{}\n")  # SR-2386: autoroute refuses a bare board
    return pcb


def _router_must_not_run(monkeypatch) -> None:
    def boom(*a, **k):
        pytest.fail("the router was launched for a board that was refused")
    monkeypatch.setattr(routing_tools, "_autoroute", boom)
    monkeypatch.setattr("kicad_mcp.autorouter.engines.route_with_engine", boom)


@pytest.mark.parametrize("engine", ["freerouting", "best"])
def test_autoroute_refuses_a_board_whose_nets_cannot_be_read(
        engine, tmp_path, monkeypatch):
    pcb = _keepout_project(tmp_path)
    pcb.write_text(re.sub(r'\(net \d+ "[^"]*"\)', "", pcb.read_text()))
    _router_must_not_run(monkeypatch)
    before = pcb.read_bytes()
    out = tmp_path / "routed.kicad_pcb"

    res = routing_tools.autoroute(str(pcb), out_pcb=str(out), engine=engine)

    assert res["ok"] is False
    assert res["stage"] == "read_board_nets"
    assert res["error"] == "board_nets_not_readable"
    assert "none resolves to a named net" in res["reason"]
    assert res["drc_clean"] is False and res["not_clean_reasons"]
    assert not out.exists() and pcb.read_bytes() == before


def test_autoroute_hands_a_readable_boards_corridors_to_the_router(
        tmp_path, monkeypatch):
    """The other half: the refusal is for unreadable nets only. The route itself
    is stubbed — this pins what the tool does BEFORE the router starts."""
    pcb = _keepout_project(tmp_path)
    seen: dict = {}

    def fake_route(pcb_in, backend, **kw):
        seen.update(kw)
        return {"ok": True, "pcb_out": None}
    monkeypatch.setattr(routing_tools, "_autoroute", fake_route)

    res = routing_tools.autoroute(str(pcb), cooperative=False, verify=False)

    assert res["ok"] is True
    (corridor,) = seen["board_keepouts"]
    assert corridor["name"] == "ANTENNA" and corridor["allow_nets"] == ["RF_ANT"]
    assert res["board_keepout_corridors"] == [corridor]


@CASES
def test_dft_tools_refuse_a_board_whose_nets_cannot_be_read(unreadable, tmp_path):
    out = tmp_path / "tp.kicad_pcb"
    for res in (fab_tools.dft_coverage(str(unreadable)),
                fab_tools.plan_test_points(str(unreadable)),
                fab_tools.plan_test_points(str(unreadable), out_pcb=str(out))):
        assert res["ok"] is False and res["error"] == "board_nets_not_readable"
        assert "none resolves to a named net" in res["reason"]
    assert not out.exists()


def test_panelize_tool_refuses_a_board_whose_nets_cannot_be_read(tmp_path):
    src = tmp_path / "dangling.kicad_pcb"
    src.write_text(UNREADABLE["dangling_ids"])
    res = fab_tools.panelize_board(str(src), str(tmp_path / "panel.kicad_pcb"), PANEL)
    assert res["ok"] is False and res["error"] == "board_nets_not_readable"
    assert not (tmp_path / "panel.kicad_pcb").exists()


@PAIR
def test_the_fab_tools_still_answer_for_a_readable_board(pcb, tmp_path):
    assert fab_tools.dft_coverage(str(pcb))["ok"] in (True, False)
    assert "error" not in fab_tools.dft_coverage(str(pcb))
    res = fab_tools.panelize_board(str(pcb), str(tmp_path / "panel.kicad_pcb"), PANEL)
    assert res["ok"] is True and res["board_count"] == 2


# --- 8. rules to check and no board to check them on is not a pass ---------------

def test_impedance_audit_is_not_ok_when_the_board_cannot_be_opened(tmp_path):
    rule = layout_rules_impedance.ImpedanceWidthRule(
        net="Y", z0_ohm=50.0, width_mm=0.4)
    res = layout_rules_impedance.check_impedance_widths(
        tmp_path / "missing.kicad_pcb", [rule])
    assert res["ok"] is False and "cannot read" in res["error"]
