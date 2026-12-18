"""SR-2296 — the OCP Discovery power board (KiCad 5.0.1) as a third-party reference.

Downloads the pinned upstream files (``kicad_mcp.corpus.third_party``; nothing is
vendored — the hardware files are under the OWF CLA, not MIT) and re-measures what
``tests/datasets/third_party_references/discovery_power_board_v1_revB/findings.json``
records. Every number asserted here is in that file; when one moves, update both.
"""
from __future__ import annotations

import collections
import json
import re
import shutil
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.network,
    pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH"),
]

NAME = "discovery_power_board_v1_revB"
DATASET = Path(__file__).parent / "datasets" / "third_party_references" / NAME
FINDINGS = json.loads((DATASET / "findings.json").read_text())


@pytest.fixture(scope="module")
def upstream() -> Path:
    from kicad_mcp.corpus.third_party import FetchError, fetch_pinned

    try:
        return fetch_pinned(NAME)
    except FetchError as exc:
        pytest.skip(f"upstream unreachable: {exc}")


@pytest.fixture
def design(upstream: Path, tmp_path: Path) -> Path:
    """A private copy: verify() writes its ERC/DRC reports beside the inputs."""
    dst = tmp_path / "design_files"
    shutil.copytree(upstream / "design_files", dst)
    return dst


def test_verify_explains_the_legacy_erc(design: Path):
    from kicad_mcp.tools.core import verify

    want = FINDINGS["verify"]
    out = verify(str(design / "discovery.kicad_pcb"), max_rows=0)   # every row: counted below
    legacy = out["erc_completeness"]["legacy_schematic"]
    assert legacy["symbols_in_file"] == want["symbols_in_file"]
    assert legacy["placed_symbols"] == want["placed_symbols"]
    assert legacy["netlist_components"] == 0
    assert legacy["violations_by_type"] == want["erc_violations_by_type"]
    assert legacy["import_artifacts"] == want["import_artifacts"]
    assert out["erc_completeness"]["trustworthy"] is False

    drc = out["drc"]
    assert drc["returncode"] == 0, drc["stderr"]  # was -11: parity segfault
    assert "legacy" in drc["parity_skipped"]
    assert drc["design_rules"]["rules_in_board"] is True
    assert drc["design_rules"]["builtin_rules"] is False
    got = collections.Counter(v["type"] for v in drc["report"]["violations"])
    assert dict(got) == want["drc_violations_by_type"]
    assert len(drc["report"]["unconnected_items"]) == 0


def test_board_pads_match_the_shipped_netlist(design: Path):
    """The parity check kicad-cli cannot run (it segfaults), done from the files."""
    ship: dict[tuple[str, str], str] = {}
    net = None
    for line in (design / "discovery.net").read_text().splitlines():
        m = re.search(r'\(net \(code \d+\) \(name "?([^)"]+)"?\)', line)
        if m:
            net = m.group(1)
        for ref, pin in re.findall(r"\(node \(ref (\S+?)\) \(pin (\S+?)\)", line):
            ship[(ref, pin)] = net
    netted: dict[tuple[str, str], str] = {}
    unnetted = 0
    for mod in re.split(r"\n  \(module ", (design / "discovery.kicad_pcb").read_text())[1:]:
        ref = re.search(r"\(fp_text reference (\S+)", mod).group(1)
        pad_re = r"\(pad (\S+) \w+ \w+(.*?)(?=\n    \(pad |\n  \)\s*$|\Z)"
        for pad in re.finditer(pad_re, mod, re.DOTALL):
            n = re.search(r'\(net \d+ "?([^)"]*)"?\)', pad.group(2))
            if n:
                netted[(ref, pad.group(1).strip('"'))] = n.group(1)
            else:
                unnetted += 1
    want = FINDINGS["parity"]
    assert len(ship) == want["netlist_nodes"]
    assert netted == ship
    assert unnetted == want["unnetted_pads"]


def _func_by_layer(d: Path) -> dict[str, Path]:
    return {re.sub(r"^discovery-", "", p.stem).replace("_", "."): p
            for p in d.iterdir() if p.suffix.lower().startswith(".g") and p.suffix != ".gbrjob"}


def _edge_gap(cu: Path, edge: Path) -> float:
    import gerbonara
    from gerbonara.utils import MM

    (ex0, ey0), (ex1, ey1) = gerbonara.rs274x.GerberFile.open(edge).bounding_box(unit=MM)
    (x0, y0), (x1, y1) = gerbonara.rs274x.GerberFile.open(cu).bounding_box(unit=MM)
    half = FINDINGS["fab_diff"]["edge_cuts_width_mm"] / 2
    return round(min(x0 - ex0 - half, y0 - ey0 - half, ex1 - half - x1, ey1 - half - y1), 3)


def test_fab_outputs_against_the_shipped_production_files(upstream: Path, tmp_path: Path):
    pytest.importorskip("gerbonara")
    import gerbonara
    from gerbonara.utils import MM

    from kicad_mcp.cli import KiCadCli

    want = FINDINGS["fab_diff"]
    cli = KiCadCli()
    pcb = upstream / "design_files" / "discovery.kicad_pcb"
    assert cli.export_gerbers(pcb, tmp_path / "gerbers").ok
    assert cli.export_drill(pcb, tmp_path / "drill").ok
    ours = _func_by_layer(tmp_path / "gerbers")
    shipped = _func_by_layer(upstream / "production_files" / "gerber")

    assert sorted(set(shipped) - set(ours)) == []
    assert sorted(set(ours) - set(shipped)) == want["layers_only_ours"]

    # Same pads, same mask openings, same outline size.
    for layer in ("F.Cu", "B.Cu"):
        for side in (ours, shipped):
            g = gerbonara.rs274x.GerberFile.open(side[layer])
            flashes = sum(type(o).__name__ == "Flash" for o in g.objects)
            assert flashes == want["copper_pad_flashes"]
    for layer in ("F.Mask", "B.Mask"):
        for side in (ours, shipped):
            g = gerbonara.rs274x.GerberFile.open(side[layer])
            assert len(g.objects) == want["mask_openings"]
    for side in (ours, shipped):
        edge = gerbonara.rs274x.GerberFile.open(side["Edge.Cuts"])
        (x0, y0), (x1, y1) = edge.bounding_box(unit=MM)
        assert [round(x1 - x0, 2), round(y1 - y0, 2)] == want["outline_bbox_mm"]

    # SR-2309: the export refill moves the pours toward the edge.
    gaps = want["pour_edge_gap_mm"]
    for layer in ("F.Cu", "B.Cu"):
        assert _edge_gap(shipped[layer], shipped["Edge.Cuts"]) == gaps["shipped"]
        assert _edge_gap(ours[layer], ours["Edge.Cuts"]) == gaps["export_gerbers_check_zones"]

    # Same holes; one MixedPlating file instead of PTH + NPTH.
    def hits(files):
        c: collections.Counter = collections.Counter()
        for p in files:
            for o in gerbonara.excellon.ExcellonFile.open(p).objects:
                c[f"{o.tool.diameter:.3f}"] += 1
        return dict(sorted(c.items()))
    shipped_drl = sorted((upstream / "production_files" / "drill").glob("*.drl"))
    our_drl = sorted((tmp_path / "drill").glob("*.drl"))
    assert [p.name for p in shipped_drl] == want["drill_files"]["shipped"]
    assert [p.name for p in our_drl] == want["drill_files"]["ours"]
    assert hits(shipped_drl) == hits(our_drl) == want["drill_hits_by_mm"]
