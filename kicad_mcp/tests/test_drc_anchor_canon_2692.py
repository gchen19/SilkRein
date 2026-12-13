"""SR-2692 — kicad-cli names different endpoint anchors for the same opens from
run to run on the same bytes (and lists a different spanning tree of cluster
pairs), so KRT's plane-finalize oracle, which routes exactly those endpoints,
produced different copper from the same board.

``kicad_mcp.drc_anchor_canon`` maps each reported pair to (net, cluster A,
cluster B) through our own connectivity and rewrites the joins canonically;
``kicad_mcp.drc_canon_shim`` puts that in front of KRT as a ``kicad-cli`` on its
PATH. Hermetic except the last test (real kicad-cli on a degraded solar_charger,
``slow``).
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp import drc_anchor_canon as dac
from kicad_mcp import drc_canon_shim as shim

REPO = Path(__file__).resolve().parents[2]

# Net N, three clusters:
#   A = R1 pad 1 (10,10) + track T1 (10,10)->(14,10) + via V1 at (14,10)
#   B = R2 pad 1 (10,20) + track T2 (10,20)->(13,20)
#   C = R3 pad 1 (30,10), joined to a bare F.Cu fill island Z (a thermal-spoke
#       vertex lands inside the pad; the pad centre sits in the fill's hole)
#   D = a second, separate island of the same zone at (40..42, 30..32)
_BOARD = """(kicad_pcb (version 20260206) (generator "pcbnew")
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal))
  {fp}
  (segment (start 10 10) (end 14 10) (width 0.25) (layer "F.Cu") (net "N") (uuid "t1"))
  (segment (start 10 20) (end 13 20) (width 0.25) (layer "F.Cu") (net "N") (uuid "t2"))
  (via (at 14 10) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "N") (uuid "v1"))
  (zone (net "N") (layer "F.Cu") (uuid "z1") (priority 0)
    (filled_polygon (layer "F.Cu") (pts (xy 30.4 10) (xy 33 9) (xy 33 11)))
    (filled_polygon (layer "F.Cu") (pts (xy 40 30) (xy 42 30) (xy 42 32) (xy 40 32))))
)
"""
_FP = """(footprint "R" (at {x} {y}) (property "Reference" "{ref}")
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "N") (uuid "{ref}p1")))"""


def _board(tmp_path: Path) -> Path:
    fps = "\n  ".join(_FP.format(x=x, y=y, ref=r)
                      for r, x, y in (("R1", 10, 10), ("R2", 10, 20), ("R3", 30, 10)))
    p = tmp_path / "b.kicad_pcb"
    p.write_text(_BOARD.format(fp=fps))
    return p


def _it(desc: str, x: float, y: float, uuid: str) -> dict:
    return {"description": desc, "pos": {"x": x, "y": y}, "uuid": uuid}


T1 = _it("Track [N] on F.Cu, length 4.0000 mm", 14, 10, "t1")
V1 = _it("Via [N] on F.Cu - B.Cu", 14, 10, "v1")
R1 = _it("Pad 1 [N] of R1 on F.Cu", 10, 10, "R1p1")
R2 = _it("Pad 1 [N] of R2 on F.Cu", 10, 20, "R2p1")
T2 = _it("Track [N] on F.Cu, length 3.0000 mm", 13, 20, "t2")
R3 = _it("Pad 1 [N] of R3 on F.Cu", 30, 10, "R3p1")
Z_C = _it("Zone [N] on F.Cu, priority 0", 33, 9, "z1")
Z_D = _it("Zone [N] on F.Cu, priority 0", 40, 30, "z1")


def _report(*pairs) -> dict:
    return {"source": "x", "violations": [], "unconnected_items": [
        {"description": dac.PAIR_DESCRIPTION, "items": list(p),
         "severity": "error", "type": "unconnected_items"} for p in pairs]}


def _canon(report: dict, board: Path) -> list:
    return dac.canonicalize(copy.deepcopy(report), board)["unconnected_items"]


def test_connectivity_puts_items_in_the_clusters_the_board_draws(tmp_path):
    items = dac.read_items(_board(tmp_path))
    roots = dac.clusters(items)
    by = {}
    for it, r in zip(items, roots, strict=True):
        key = it.uuid if it.kind != "zone" else f"z@{it.poly[0][0]:g}"
        by[key] = r
    assert by["R1p1"] == by["t1"] == by["v1"]                 # A
    assert by["R2p1"] == by["t2"]                             # B
    assert by["R3p1"] == by["z@30.4"]                         # C: through the spoke vertex
    assert len({by["R1p1"], by["R2p1"], by["R3p1"], by["z@40"]}) == 4


def test_stacked_pads_are_one_cluster(tmp_path):
    """USB-C A1 + B12 share a centre: KiCad joins them, so must we — else the
    tie between them is settled by the run's fill, not by the board (SR-2692)."""
    fps = "\n  ".join(_FP.format(x=50, y=50, ref=r) for r in ("J1", "J2"))
    p = tmp_path / "s.kicad_pcb"
    p.write_text(_BOARD.format(fp=fps))
    items = dac.read_items(p)
    roots = dac.clusters(items)
    pads = [r for it, r in zip(items, roots, strict=True) if it.kind == "pad"]
    assert len(pads) == 2 and pads[0] == pads[1]


def test_two_runs_that_differ_only_in_anchors_and_tree_shape_agree(tmp_path):
    """The SR-2692 failure in miniature: the same three clusters, joined by a
    different spanning tree, through different anchors, in a different order."""
    board = _board(tmp_path)
    run1 = _report((T1, R2), (T2, R3))                    # A-B, B-C
    run2 = _report((Z_C, V1), (R1, T2))                   # C-A, A-B
    assert json.dumps(run1) != json.dumps(run2)
    c1, c2 = _canon(run1, board), _canon(run2, board)
    assert c1 == c2
    assert len(c1) == 2                                   # KiCad's count stands
    # each join still names two different items of two different clusters
    pairs = [tuple(i["uuid"] for i in e["items"]) for e in c1]
    assert all(a != b for a, b in pairs)


def test_canonical_descriptions_parse_the_way_krt_reads_them(tmp_path):
    out = _canon(_report((T1, R2), (T2, R3)), _board(tmp_path))
    net_re = re.compile(r"\[(.*)\]")
    for e in out:
        for it in e["items"]:
            assert net_re.search(it["description"]).group(1) == "N"
            assert set(it["pos"]) == {"x", "y"}


def test_a_bare_fill_side_anchors_on_its_nearest_vertex(tmp_path):
    out = _canon(_report((R2, Z_D)), _board(tmp_path))
    (e,) = out
    descs = sorted(i["description"] for i in e["items"])
    assert descs[1].startswith("Zone [N] on F.Cu")
    zone = next(i for i in e["items"] if i["description"].startswith("Zone"))
    assert (zone["pos"]["x"], zone["pos"]["y"]) in {(40, 30), (42, 30), (42, 32), (40, 32)}


def test_entries_it_cannot_place_are_kept_as_kicad_wrote_them(tmp_path):
    ghost = _it("Pad 9 [N] of R9 on F.Cu", 1, 1, "nope")
    rep = dac.canonicalize(_report((ghost, R1), (R1, T1)), _board(tmp_path))
    raw = rep[dac.STATS_KEY]["raw"]
    assert raw == {"item_not_found": 1, "same_cluster_in_our_model": 1}
    items = [e["items"] for e in rep["unconnected_items"]]
    assert [ghost, R1] in items and [R1, T1] in items


def test_shim_only_rewrites_json_drc():
    assert shim._parse(["pcb", "drc", "b.kicad_pcb", "--format", "json", "-o", "o.json",
                        "--severity-all", "--refill-zones"]) == (2, "o.json")
    assert shim._parse(["pcb", "drc", "b.kicad_pcb", "-o", "o.rpt"]) is None
    assert shim._parse(["pcb", "export", "gerbers", "b.kicad_pcb"]) is None
    assert shim._parse(["version"]) is None


def test_shim_env_switch_and_no_kicad(tmp_path):
    assert shim.shim_env({shim.SWITCH_ENV: "0", "PATH": os.environ.get("PATH", "")}) == {}
    assert shim.shim_env({"PATH": str(tmp_path)}) == {}       # no kicad-cli there


def test_krt_runs_get_the_shim_on_path(monkeypatch, tmp_path):
    from kicad_mcp.autorouter import routability_backend as rb
    fake = {"PATH": "/shim:/usr/bin", shim.REAL_ENV: "/usr/bin/kicad-cli"}
    monkeypatch.setattr(rb._drc_canon_shim, "shim_env", lambda: dict(fake))
    seen = {}

    def run(cmd, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(rb.subprocess, "run", run)
    be = rb.KiCadRoutingToolsBackend.__new__(rb.KiCadRoutingToolsBackend)
    be.dir = tmp_path
    be._run_krt(["true"], 5, tmp_path / "absent.kicad_pcb")
    assert seen["env"]["PATH"] == "/shim:/usr/bin"
    assert seen["env"][shim.REAL_ENV] == "/usr/bin/kicad-cli"


def _degrade(src: Path, dst: Path) -> None:
    """solar_charger with every third top-level track/via dropped (SR-2692's board)."""
    text = src.read_text()
    out, pos, k = [], 0, 0
    for m in re.finditer(r"\n\t\((segment|via|arc)\b", text):
        if m.start() < pos:
            continue
        s = j = m.start() + 2                       # the block's own '('
        depth = 0
        while True:
            depth += {"(": 1, ")": -1}.get(text[j], 0)
            if depth == 0:
                break
            j += 1
        out.append(text[pos:s])
        if k % 3 != 2:
            out.append(text[s:j + 1])
        k, pos = k + 1, j + 1
    out.append(text[pos:])
    dst.write_text("".join(out))


@pytest.mark.slow
@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_repeat_drc_through_the_shim_is_byte_identical(tmp_path):
    """Real kicad-cli, same bytes, three times: raw anchors differ run to run (SR-2692's
    measurement: all 5 sorted hashes distinct), the shimmed report must not."""
    src = REPO / "solar_charger" / "solar_charger.kicad_pcb"
    board = tmp_path / "deg.kicad_pcb"
    _degrade(src, board)
    shutil.copyfile(src.with_suffix(".kicad_pro"), board.with_suffix(".kicad_pro"))
    before = board.read_bytes()
    env = {**os.environ, **shim.shim_env()}
    hashes, counts = [], []
    for i in range(3):
        out = tmp_path / f"drc{i}.json"
        r = subprocess.run(["kicad-cli", "pcb", "drc", str(board), "--format", "json",
                            "-o", str(out), "--severity-all", "--refill-zones"],
                           env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=600, check=False)
        assert r.returncode in (0, 5), r.stderr
        rep = json.loads(out.read_text())
        stats = rep[dac.STATS_KEY]
        assert stats["canonical"] >= 0.95 * stats["entries"], stats
        counts.append(len(rep["unconnected_items"]))
        hashes.append(hashlib.sha256(
            json.dumps(rep["unconnected_items"]).encode()).hexdigest())
    assert counts[0] > 100
    assert len(set(hashes)) == 1, hashes
    assert board.read_bytes() == before                    # the caller's board is never written
