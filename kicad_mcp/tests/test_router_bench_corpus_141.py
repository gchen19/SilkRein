"""#141 — the PCBWorld D3 real-board corpus for ``router_bench``.

No network and no KiCad: the fetch runs against a local repository, the committed
manifest is checked for shape, the
subsets for size and determinism, and the clean-pass table for what it counts.
The conversion itself is exercised by ``router_bench_corpus.py prepare``.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import router_bench  # noqa: E402
import router_bench_corpus as corpus  # noqa: E402


@pytest.fixture(scope="module")
def manifest() -> dict:
    return corpus.load_manifest()


def test_manifest_is_the_d3_eval_split(manifest):
    tiers = [b["tier"] for b in manifest["boards"]]
    assert (tiers.count("A"), tiers.count("B"), tiers.count("C")) == (99, 10, 10)
    assert manifest["pcbench_commit"] == corpus.PCBENCH_COMMIT
    ids = [b["id"] for b in manifest["boards"]]
    assert len(set(ids)) == len(ids)
    for b in manifest["boards"]:
        assert b["id"].split("_", 1)[1] == b["pcbench"]
        assert len(b["sha256"]) == 64
        assert isinstance(b["licenses"], list)


def test_manifest_carries_no_board_content():
    """Boards keep their upstream licenses (many name none), so only metadata
    may be committed — the manifest must stay small."""
    assert corpus.MANIFEST.stat().st_size < 100_000
    assert "(kicad_pcb" not in corpus.MANIFEST.read_text()


def test_pr50_is_stratified_and_deterministic(manifest):
    ids = corpus.subset(manifest, "pr50")
    assert len(ids) == 50 and len(set(ids)) == 50
    assert ids == corpus.subset(manifest, "pr50")
    tier = {b["id"]: b["tier"] for b in manifest["boards"]}
    assert [tier[i] for i in ids].count("A") == corpus.PR50_A
    assert set(corpus.subset(manifest, "b")) <= set(ids)
    assert set(corpus.subset(manifest, "c")) <= set(ids)
    a = corpus.subset(manifest, "a")
    assert a[0] in ids and a[-1] in ids                      # spans the size range


def test_subsets_cover_the_tiers(manifest):
    assert len(corpus.subset(manifest, "all")) == 119
    assert len(corpus.subset(manifest, "a")) == 99
    with pytest.raises(ValueError):
        corpus.subset(manifest, "nope")


def test_board_entry_takes_the_bench_name(manifest):
    first = manifest["boards"][0]
    assert corpus.board_entry(manifest, corpus.PREFIX + first["id"]) == first
    with pytest.raises(KeyError):
        corpus.board_entry(manifest, "d3:9999_missing")


@pytest.mark.parametrize(("raw", "want"), [
    (None, []),
    ("MIT", ["MIT"]),
    ({"name": "MIT", "link": "x"}, ["MIT"]),
    ([{"name": "GPL"}, {"name": "MIT"}, {"link": "y"}], ["?", "GPL", "MIT"]),
])
def test_license_names_takes_every_pcbench_shape(raw, want):
    assert corpus.license_names(raw) == want


def test_build_manifest_reads_pcbench_metadata(tmp_path):
    pcbs = tmp_path / "PCBs"
    for folder in ("small_one", "big_one"):
        (pcbs / folder).mkdir(parents=True)
        (pcbs / folder / "processed.kicad_pcb").write_text(f"(kicad_pcb {folder})")
        (pcbs / folder / "metadata.json").write_text(json.dumps(
            {"source": f"https://example.org/{folder}", "layers": 2,
             "licenses": {"name": "MIT"}}))
    d3 = {"easy": {"test": ["0001_small_one"]}, "medium": {"test": []},
          "hard": {"test": ["0900_big_one"]}}
    man = corpus.build_manifest(d3, pcbs, pcbworld_commit="abc")
    assert [(b["id"], b["tier"], b["licenses"]) for b in man["boards"]] == [
        ("0001_small_one", "A", ["MIT"]), ("0900_big_one", "C", ["MIT"])]
    assert man["boards"][0]["sha256"] == corpus.sha256(pcbs / "small_one" / "processed.kicad_pcb")


def test_convert_refuses_a_moved_upstream_file(tmp_path, monkeypatch):
    pcbs = tmp_path / "PCBench" / "PCBs" / "b"
    pcbs.mkdir(parents=True)
    (pcbs / "processed.kicad_pcb").write_text("(kicad_pcb changed)")
    monkeypatch.setattr(corpus, "ensure_pcbench", lambda root=None: tmp_path / "PCBench" / "PCBs")
    entry = {"id": "0001_b", "pcbench": "b", "sha256": "0" * 64}
    with pytest.raises(RuntimeError, match="sha256"):
        corpus.convert(entry, root=tmp_path, kicad_python="unused")


def test_a_cached_board_without_its_project_is_converted_again(tmp_path, monkeypatch):
    pcbs = tmp_path / "PCBench" / "PCBs" / "b"
    pcbs.mkdir(parents=True)
    (pcbs / "processed.kicad_pcb").write_text("(kicad_pcb)")
    monkeypatch.setattr(corpus, "ensure_pcbench", lambda root=None: tmp_path / "PCBench" / "PCBs")
    calls = []

    def fake_kicad(cmd, **kw):
        calls.append(cmd)
        Path(cmd[-1]).write_text("(kicad_pcb)")
        Path(cmd[-1]).with_suffix(".kicad_pro").write_text("{}")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(corpus.subprocess, "run", fake_kicad)
    entry = {"id": "0001_b", "pcbench": "b",
             "sha256": corpus.sha256(pcbs / "processed.kicad_pcb")}
    pcb = corpus.convert(entry, root=tmp_path, kicad_python="unused")
    pro = pcb.with_suffix(".kicad_pro")
    assert pro.exists() and len(calls) == 1
    corpus.convert(entry, root=tmp_path, kicad_python="unused")
    assert len(calls) == 1                       # a complete board is not converted twice
    pro.unlink()
    assert corpus.convert(entry, root=tmp_path, kicad_python="unused") == pcb
    assert pro.exists() and len(calls) == 2


@pytest.fixture
def upstream(tmp_path, monkeypatch):
    """A local stand-in for PCBench whose ``main`` tip is the pinned commit."""
    src = tmp_path / "upstream"
    board = src / "PCBs" / "b" / "processed.kicad_pcb"
    board.parent.mkdir(parents=True)
    board.write_text("(kicad_pcb)")
    (src / "README.md").write_text("r")

    def git(*a):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *a],
                              cwd=src, check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q", "-b", "main")
    git("add", ".")
    git("commit", "-q", "-m", "boards")
    git("config", "uploadpack.allowFilter", "true")
    git("config", "uploadpack.allowAnySHA1InWant", "true")
    monkeypatch.setattr(corpus, "PCBENCH_URL", src.as_uri())
    monkeypatch.setattr(corpus, "PCBENCH_COMMIT", git("rev-parse", "HEAD"))
    return git


def test_a_fresh_clone_already_at_the_pin_still_gets_its_files(tmp_path, upstream):
    """#657: the clone's HEAD is the pinned commit, so nothing was checked out and
    a clean machine converted 0 of 119 boards."""
    pcbs = corpus.ensure_pcbench(tmp_path / "cache")
    assert (pcbs / "b" / "processed.kicad_pcb").read_text() == "(kicad_pcb)"


@pytest.mark.parametrize("index_lost", [False, True])
def test_a_checkout_that_was_cut_off_is_completed(tmp_path, upstream, index_lost):
    pcbs = corpus.ensure_pcbench(tmp_path / "cache")
    (pcbs / "b" / "processed.kicad_pcb").unlink()
    if index_lost:
        (pcbs.parent / ".git" / "index").unlink()
    assert corpus.ensure_pcbench(tmp_path / "cache") == pcbs
    assert (pcbs / "b" / "processed.kicad_pcb").exists()


@pytest.mark.parametrize("cut_off", [False, True])
def test_a_pin_behind_the_tip_is_checked_out(tmp_path, upstream, cut_off):
    (tmp_path / "upstream" / "PCBs" / "b" / "processed.kicad_pcb").write_text("(kicad_pcb moved)")
    upstream("commit", "-q", "-a", "-m", "moved")
    if cut_off:             # HEAD is still the tip, no index, a stray file on disk
        repo = tmp_path / "cache" / "PCBench"
        upstream("clone", "-q", "--no-checkout", corpus.PCBENCH_URL, str(repo))
        (repo / "PCBs" / "b").mkdir(parents=True)
        (repo / "PCBs" / "b" / "processed.kicad_pcb").write_text("(kic")
    pcbs = corpus.ensure_pcbench(tmp_path / "cache")
    assert (pcbs / "b" / "processed.kicad_pcb").read_text() == "(kicad_pcb)"


def test_a_lock_left_by_a_killed_git_is_named(tmp_path, upstream):
    pcbs = corpus.ensure_pcbench(tmp_path / "cache")
    (pcbs / "b" / "processed.kicad_pcb").unlink()
    (pcbs.parent / ".git" / "index.lock").touch()
    with pytest.raises(RuntimeError, match=r"index\.lock"):
        corpus.ensure_pcbench(tmp_path / "cache")


def _rows(tmp_path: Path) -> Path:
    base = {"unconnected": 9, "drc_errors": 2, "drc_kinds": {"solder_mask_bridge": 2}}
    rows = [{"event": "start"}]
    for b, tier, ref_err in (("d3:a1", "A", 2), ("d3:a2", "A", 3), ("d3:c1", "C", 2)):
        rows.append({"board": b, "event": "built", "tier": tier, "baseline": base,
                     "reference": {"unconnected": 0, "drc_errors": ref_err}})

    def row(b, e, rep=0, **kw):
        return {"board": b, "engine": e, "rep": rep, "ok": True, "unconnected": 0,
                "net_new_errors": 0, "drc_errors": 2, **kw}
    rows += [
        row("d3:a1", "fr"), row("d3:a1", "krt"),
        row("d3:a2", "fr", unconnected=1), row("d3:a2", "krt"),
        row("d3:a2", "krt", rep=1, net_new_errors=1),        # one dirty rep spoils it
        row("d3:c1", "fr", ok=False, reason="timeout"),
        # no krt row at all for c1: counts as not clean
    ]
    p = tmp_path / "rows.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return p


def test_clean_pass_table_counts_per_tier(tmp_path, capsys):
    assert router_bench.report([_rows(tmp_path)]) == 0
    out = capsys.readouterr().out
    table = {ln.split("|")[1].strip(): [c.strip() for c in ln.strip("|").split("|")]
             for ln in out.splitlines() if ln.startswith(("| A |", "| C |", "| all |"))}
    # columns: tier, boards, fr, krt, any, reference
    assert table["A"][1:] == ["2", "1 (50%)", "1 (50%)", "1 (50%)", "1 (50%)"]
    assert table["C"][1:] == ["1", "0 (0%)", "0 (0%)", "0 (0%)", "1 (100%)"]
    assert table["all"][1:] == ["3", "1 (33%)", "1 (33%)", "1 (33%)", "2 (67%)"]


def test_no_clean_pass_table_without_a_corpus(tmp_path):
    rows = [{"board": "bq", "event": "built", "baseline": {}},
            {"board": "bq", "engine": "fr", "ok": True, "unconnected": 0}]
    assert router_bench.clean_pass_table(rows) == []


def _bridge(*items: str) -> dict:
    return {"type": "solder_mask_bridge", "severity": "error",
            "description": "Front solder mask aperture bridges items with different nets",
            "items": [{"description": d} for d in items]}


@pytest.mark.parametrize(("items", "is_error"), [
    (("Pad 1 [/TDI] of U2 on B.Cu", "Pad 2 [N2] of U2 on B.Cu"), False),
    (("PTH pad 3 [A] of Q1", "PTH pad 2 [B] of Q1"), False),
    (("NPTH pad of J4", "NPTH pad of J5"), False),
    (("Track [GND] on F.Cu, length 1.9 mm", "PTH pad 12 [N] of J1"), True),
    (("Arc [GND] on F.Cu, length 0.3 mm", "Pad 1 [N] of C1 on F.Cu"), True),
    (("Via [RX] on F.Cu - B.Cu", "Pad 2 [TX] of J1 on B.Cu"), True),
])
def test_mask_bridge_is_an_error_only_with_routed_copper(items, is_error):
    """User policy (#141): pad-only bridges are warnings; another net's track,
    arc or via exposed in a pad's opening is an assembly short, so an error."""
    assert router_bench.mask_bridge_is_error(_bridge(*items)) is is_error


def test_census_demotes_pad_only_bridges():
    rep = {"unconnected_items": [],
           "violations": [_bridge("Pad 1 [A] of U1 on F.Cu", "Pad 2 [B] of U1 on F.Cu"),
                          _bridge("Track [A] on F.Cu, length 1 mm", "Pad 2 [B] of U1 on F.Cu"),
                          {"type": "clearance", "severity": "error", "items": []},
                          {"type": "silk_overlap", "severity": "warning", "items": []}]}
    c = router_bench.census(rep)
    assert c["drc_errors"] == 2 and c["mask_bridge_pad_only"] == 1
    assert c["drc_kinds"] == {"solder_mask_bridge": 1, "clearance": 1}


def test_regrade_rescores_from_saved_reports(tmp_path):
    work = tmp_path / "work"
    (work / "bq").mkdir(parents=True)
    pad = _bridge("Pad 1 [A] of U1 on F.Cu", "Pad 2 [B] of U1 on F.Cu")
    trk = _bridge("Track [A] on F.Cu, length 1 mm", "Pad 2 [B] of U1 on F.Cu")
    (work / "bq" / "pre.drc.json").write_text(json.dumps({"violations": [pad]}))
    (work / "bq" / "fr.rep0.drc.json").write_text(json.dumps({"violations": [pad, pad, trk]}))
    rows = tmp_path / "rows.jsonl"
    rows.write_text("\n".join(json.dumps(r) for r in [
        {"board": "bq", "event": "built", "baseline": {"drc_errors": 1, "unconnected": 0}},
        {"board": "bq", "engine": "fr", "rep": 0, "ok": True, "unconnected": 0,
         "drc_errors": 3, "net_new_errors": 2},
        {"board": "bq", "engine": "krt", "rep": 0, "ok": True, "unconnected": 0},
    ]) + "\n")
    out = tmp_path / "re.jsonl"
    assert router_bench.regrade(rows, work, out) == 0
    built, fr, krt = (json.loads(ln) for ln in out.read_text().splitlines())
    assert built["baseline"]["drc_errors"] == 0
    assert (fr["drc_errors"], fr["net_new_errors"], fr["mask_bridge_pad_only"]) == (1, 1, 2)
    assert krt["regrade_missing"] is True


def test_a_bench_copy_carries_the_project_and_the_custom_rules(tmp_path):
    src, dst = tmp_path / "src.kicad_pcb", tmp_path / "dst.kicad_pcb"
    src.write_text("(kicad_pcb)")
    src.with_suffix(".kicad_pro").write_text("{}")
    src.with_suffix(".kicad_dru").write_text("(version 1)")
    router_bench._copy_pair(src, dst)
    assert dst.with_suffix(".kicad_pro").read_text() == "{}"
    assert dst.with_suffix(".kicad_dru").read_text() == "(version 1)"
    src.with_suffix(".kicad_dru").unlink()      # a rebuild that emits no rules
    router_bench._copy_pair(src, dst)
    assert not dst.with_suffix(".kicad_dru").exists()
