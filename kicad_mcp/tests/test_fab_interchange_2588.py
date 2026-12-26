"""SR-2588 — IPC-D-356 / IPC-2581 / ODB++ as ``export`` kinds and as an opt-in
of ``export_fab_package``.

The acceptance checks run on ``solar_charger`` (a copy — the tracked project is
never written to): IPC-2581 parses as XML, the D-356 net count is the board's,
the ODB++ archive has a matrix. The default bundle is pinned: same kicad-cli
subcommands, same manifest keys, same files as before the opt-in existed.
"""
from __future__ import annotations

import json
import re
import shutil
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pytest

from kicad_mcp import fab_interchange as fi

REPO_ROOT = Path(__file__).resolve().parent.parent
SOLAR = REPO_ROOT.parent / "solar_charger"
LPF = REPO_ROOT / "examples" / "phase_8" / "two_stage_lpf.kicad_pcb"


@pytest.fixture(scope="module")
def cli():
    from kicad_mcp.cli import KiCadCli
    try:
        return KiCadCli()
    except Exception as exc:
        pytest.skip(f"kicad-cli unavailable: {exc}")


@pytest.fixture(scope="module")
def solar(tmp_path_factory) -> Path:
    if not (SOLAR / "solar_charger.kicad_pcb").is_file():
        pytest.skip("solar_charger not present")
    dst = tmp_path_factory.mktemp("solar_2588")
    for src in SOLAR.iterdir():
        if src.is_file() and (src.suffix.startswith(".kicad_")
                              or src.name.endswith("-lib-table")):
            shutil.copy(src, dst / src.name)
    return dst / "solar_charger.kicad_pro"


def _stage_lpf(tmp_path: Path) -> Path:
    if not LPF.is_file():
        pytest.skip(f"fixture missing: {LPF}")
    for suf in (".kicad_pro", ".kicad_sch", ".kicad_pcb"):
        shutil.copy(LPF.with_suffix(suf), tmp_path / LPF.with_suffix(suf).name)
    return tmp_path / LPF.with_suffix(".kicad_pro").name


_NET = r'\(net (?:\d+ )?"((?:[^"\\]|\\.)+)"\)'


def _board_nets_by_regex(pcb: Path) -> set[str]:
    """Independent of ``board_test_nets`` (no s-expression parse): the net of
    every pad (a ``(net …)`` line three tabs deep, inside a footprint's pad)
    and of every top-level via block."""
    text = pcb.read_text()
    names = set(re.findall(rf"^\t\t\t{_NET}$", text, re.MULTILINE))
    for via in re.finditer(r"^\t\(via\n.*?^\t\)$", text, re.MULTILINE | re.DOTALL):
        names.update(re.findall(rf"^\t\t{_NET}$", via.group(0), re.MULTILINE))
    return names


# --- the export tool, through the registered server --------------------------


@pytest.fixture(scope="module")
def solar_export(solar, cli, tmp_path_factory) -> tuple[dict, Path]:
    import asyncio

    from kicad_mcp.server import mcp

    out = tmp_path_factory.mktemp("solar_2588_export")
    res = asyncio.run(mcp.call_tool("export", {
        "project_path": str(solar), "out_dir": str(out),
        "kinds": ["ipcd356", "ipc2581", "odb"]}))
    payload = res[1] if isinstance(res, tuple) else json.loads(res[0].text)
    return payload, out


def test_export_tool_writes_the_three_files_and_nothing_else(solar_export):
    res, out = solar_export
    assert sorted(res) == ["ipc2581", "ipcd356", "odb"]
    for kind, r in res.items():
        assert r["ok"] and r["check"]["ok"], (kind, r)
    assert sorted(p.name for p in out.iterdir()) == [
        "solar_charger.d356", "solar_charger.ipc2581.xml", "solar_charger.odb.zip"]
    assert all(p.stat().st_size > 0 for p in out.iterdir())


def test_ipc2581_parses_as_xml_and_carries_the_board(solar_export, solar):
    res, out = solar_export
    root = ElementTree.parse(out / "solar_charger.ipc2581.xml").getroot()
    assert root.tag.endswith("}IPC-2581") and root.get("revision") == "C"
    chk = res["ipc2581"]["check"]
    assert chk["steps"] == 1 and chk["layers"] > 4 and chk["components"] > 100
    assert chk["net_count"] == len(_board_nets_by_regex(solar.with_suffix(".kicad_pcb")))


def test_ipcd356_net_count_agrees_with_the_board(solar_export, solar):
    res, out = solar_export
    pcb = solar.with_suffix(".kicad_pcb")
    board = _board_nets_by_regex(pcb)
    assert fi.board_test_nets(pcb) == board and len(board) > 100
    lines = (out / "solar_charger.d356").read_text().splitlines()
    assert lines[-1].startswith("999")
    in_file = {ln[3:17].strip() for ln in lines if re.match(r"3\d7", ln)} - {"N/C"}
    assert len(in_file) == len(board)
    chk = res["ipcd356"]["check"]
    assert chk["net_count"] == chk["board_net_count"] == len(board)
    assert chk["long_net_names"] == sum(len(n) > 14 for n in board) > 0


def test_odb_archive_has_a_matrix(solar_export):
    res, out = solar_export
    with zipfile.ZipFile(out / "solar_charger.odb.zip") as zf:
        assert zf.testzip() is None
        matrix = zf.read("matrix/matrix").decode()
    assert "STEP {" in matrix and "LAYER {" in matrix
    chk = res["odb"]["check"]
    assert chk["matrix"] == "matrix/matrix" and chk["steps"] and chk["layers"] > 4


def test_export_default_kinds_do_not_include_the_new_ones(tmp_path, cli, monkeypatch):
    from kicad_mcp.cli import KiCadCli
    from kicad_mcp.tools import core

    ran: list[tuple] = []
    real = KiCadCli._run
    monkeypatch.setattr(KiCadCli, "_run",
                        lambda self, *a: (ran.append(a[:3]), real(self, *a))[1])
    res = core.export(str(_stage_lpf(tmp_path)), str(tmp_path / "out"))
    assert sorted(res) == ["bom", "drill", "gerbers", "netlist", "pcb_pdf",
                           "sch_pdf", "step"]
    assert not {k for _, _, k in ran} & set(fi.KINDS)


# --- IPC-D-356's 14-character name field -------------------------------------


def test_two_nets_with_one_14_char_tail_stay_two_nets(tmp_path, cli):
    """KiCad keeps the last 14 characters; the count check must not call a
    collision-renamed pair one net, nor miss a real merge."""
    pcb = _stage_lpf(tmp_path).with_suffix(".kicad_pcb")
    text = pcb.read_text()
    text = text.replace('"STAGE1"', '"/amp1/FEEDBACK_DIVIDER_MID"')
    text = text.replace('"VOUT"', '"/amp2/FEEDBACK_DIVIDER_MID"')
    pcb.write_text(text)
    out = tmp_path / "b.d356"
    assert cli.export_ipcd356(pcb, out).ok
    chk = fi.check_ipcd356(out, pcb)
    assert chk["ok"], chk
    assert chk["net_count"] == chk["board_net_count"] == 4
    assert chk["long_net_names"] == 2


# --- malformed files are failures --------------------------------------------


def test_checks_reject_missing_empty_and_malformed(tmp_path):
    assert not fi.check("ipc2581", tmp_path / "nope.xml")["ok"]
    empty = tmp_path / "e.d356"
    empty.write_text("")
    assert "missing or empty" in fi.check("ipcd356", empty)["problems"][0]

    xml = tmp_path / "t.xml"
    xml.write_text('<?xml version="1.0"?><IPC-2581 revision="C"><Content>')
    assert "well-formed" in fi.check("ipc2581", xml)["problems"][0]
    xml.write_text('<?xml version="1.0"?><Other/>')
    assert not fi.check("ipc2581", xml)["ok"]

    d356 = tmp_path / "t.d356"
    d356.write_text("P  CODE 00\n327GND              C1    -1\n")
    chk = fi.check("ipcd356", d356)
    assert not chk["ok"] and any("999" in p for p in chk["problems"])

    z = tmp_path / "t.zip"
    z.write_bytes(b"not a zip")
    assert not fi.check("odb", z)["ok"]
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("steps/pcb/profile", "x")
    assert "matrix" in fi.check("odb", z)["problems"][0]


def test_a_net_missing_from_the_d356_is_a_problem(tmp_path, cli):
    pcb = _stage_lpf(tmp_path).with_suffix(".kicad_pcb")
    out = tmp_path / "b.d356"
    assert cli.export_ipcd356(pcb, out).ok
    assert fi.check_ipcd356(out, pcb)["ok"]
    out.write_text("".join(ln for ln in out.read_text().splitlines(True)
                           if "VIN" not in ln))
    chk = fi.check_ipcd356(out, pcb)
    assert not chk["ok"] and chk["net_count"] == chk["board_net_count"] - 1


def test_cli_wrappers_refuse_unknown_options(cli, tmp_path):
    with pytest.raises(ValueError):
        cli.export_ipc2581("x.kicad_pcb", tmp_path / "x.xml", version="D")
    with pytest.raises(ValueError):
        cli.export_odb("x.kicad_pcb", tmp_path / "x.zip", compression="rar")


# --- export_fab_package ------------------------------------------------------

#: The default bundle of ``two_stage_lpf`` (``include_3d=False``) as it was
#: before SR-2588. A file or key added to the DEFAULT bundle fails here.
_DEFAULT_SUBCOMMANDS = {
    ("pcb", "drc"), ("pcb", "export", "gerbers"), ("pcb", "export", "drill"),
    ("pcb", "export", "pos"), ("sch", "export", "bom"), ("pcb", "export", "pdf"),
    ("sch", "export", "pdf"),
    ("sch", "export", "netlist"),   # SR-2607: pos DNP reconciled against the schematic
}
_DEFAULT_MANIFEST_KEYS = [
    "project_name", "generated_at", "kicad_version", "source", "files",
    "warnings", "errors", "drc", "zone_refill", "dnp_reconcile",
    "stackup",                                    # SR-2555: always present
    "gerber_layers"]                              # #708: always present
_DEFAULT_CATEGORIES = {"gerbers", "drill", "pos", "bom", "pdf", "drc", "stackup"}


def _spy(monkeypatch) -> list[tuple]:
    from kicad_mcp.cli import KiCadCli

    ran: list[tuple] = []
    real = KiCadCli._run

    def run(self, *args, **kw):
        if args[0] != "version" and not args[0].startswith("-"):
            ran.append(tuple(args[:3]) if args[1] == "export" else tuple(args[:2]))
        return real(self, *args, **kw)

    monkeypatch.setattr(KiCadCli, "_run", run)
    return ran


def _fab(pro: Path, out: Path, **kw) -> dict:
    from kicad_mcp.tools import fab
    return fab.export_fab_package(str(pro), str(out), include_3d=False, **kw)


def test_default_bundle_is_what_it_was(tmp_path, cli, monkeypatch):
    ran = _spy(monkeypatch)
    res = _fab(_stage_lpf(tmp_path), tmp_path / "fab")
    assert res["ok"], res["errors"]
    assert set(ran) == _DEFAULT_SUBCOMMANDS
    assert "interchange" not in res
    manifest_text = Path(res["manifest_path"]).read_text()
    manifest = json.loads(manifest_text)
    assert list(manifest) == _DEFAULT_MANIFEST_KEYS
    assert {f["category"] for f in manifest["files"]} == _DEFAULT_CATEGORIES
    assert sorted(p.name for p in (tmp_path / "fab").iterdir()) == [
        "README.md", "STACKUP_ORDER_NOTE.txt", "bom.csv", "drc.json", "drill",
        "gerbers", "manifest.json", "pcb.pdf", "pick_and_place.csv",
        "schematic.pdf"]
    readme = (tmp_path / "fab" / "README.md").read_text()
    # SR-2734: per-file SHA-256 digests change every run (gerbers carry a
    # timestamp), and a digest can contain "d356" by chance — strip them.
    digest = re.compile(r"\b[0-9a-f]{64}\b")
    manifest_words = digest.sub("", manifest_text)
    readme_words = digest.sub("", readme)
    for word in ("interchange", "ipc", "IPC", "odb", "ODB", "d356"):
        assert word not in manifest_words and word not in readme_words, word


def test_opt_in_adds_only_the_three_files(tmp_path, cli, monkeypatch):
    pro = _stage_lpf(tmp_path)
    base = _fab(pro, tmp_path / "base")
    ran = _spy(monkeypatch)
    res = _fab(pro, tmp_path / "fab", interchange=["odb", "ipcd356", "ipc2581"])
    assert res["ok"], res["errors"]
    assert set(ran) - _DEFAULT_SUBCOMMANDS == {
        ("pcb", "export", k) for k in fi.KINDS}

    def files(r):
        return {f["path"]: f["category"] for f in r["files"]}

    added = {p: c for p, c in files(res).items() if p not in files(base)}
    assert added == {"board.d356": "ipcd356", "board.ipc2581.xml": "ipc2581",
                     "board.odb.zip": "odb"}
    assert {p: c for p, c in files(res).items() if p not in added} == files(base)

    manifest = json.loads(Path(res["manifest_path"]).read_text())
    assert list(manifest) == [*_DEFAULT_MANIFEST_KEYS, "interchange"]
    assert manifest["interchange"] == res["interchange"]
    assert list(res["interchange"]) == ["ipcd356", "ipc2581", "odb"]
    import hashlib
    for f in manifest["files"]:
        if f["path"] in added:
            data = (tmp_path / "fab" / f["path"]).read_bytes()
            assert f["size_bytes"] == len(data) > 0
            assert f["sha256"] == hashlib.sha256(data).hexdigest()
    d356 = res["interchange"]["ipcd356"]
    assert d356["ok"] and d356["net_count"] == d356["board_net_count"] == 4
    readme = (tmp_path / "fab" / "README.md").read_text()
    assert "### `ipcd356` — 1 file" in readme and "(no description)" not in readme


def test_unknown_interchange_kind_warns_and_exports_the_rest(tmp_path, cli):
    res = _fab(_stage_lpf(tmp_path), tmp_path / "fab",
               interchange=["gencad", "ipcd356"])
    assert res["ok"], res["errors"]
    assert any("unknown interchange kinds ['gencad']" in w for w in res["warnings"])
    assert list(res["interchange"]) == ["ipcd356"]


def test_a_malformed_interchange_file_is_an_error(tmp_path, cli, monkeypatch):
    from kicad_mcp.cli import KiCadCli

    real = KiCadCli.export_ipc2581

    def truncated(self, pcb, out_file, **kw):
        res = real(self, pcb, out_file, **kw)
        Path(out_file).write_text(Path(out_file).read_text()[:2000])
        return res

    monkeypatch.setattr(KiCadCli, "export_ipc2581", truncated)
    res = _fab(_stage_lpf(tmp_path), tmp_path / "fab", interchange=["ipc2581"])
    assert not res["ok"]
    assert any("export_ipc2581" in e and "well-formed" in e for e in res["errors"])
    assert res["interchange"]["ipc2581"]["ok"] is False
