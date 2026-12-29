"""#800 — ODB++ exports that overlap do not damage each other, and a damaged job fails.

kicad-cli builds every job in ``<temporary directory>/kicad/odb``. Two runs at once
shared it, and both exited 0 with files missing from the archives.
"""
from __future__ import annotations

import re
import shutil
import tarfile
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from silkrein.core import odb_job
from silkrein.core.cli import CliResult, KiCadCli
from silkrein.fab import fab_interchange as fi

LPF = (Path(__file__).resolve().parent.parent / "examples" / "phase_8"
       / "two_stage_lpf.kicad_pcb")


@pytest.fixture(scope="module")
def cli():
    try:
        return KiCadCli()
    except Exception as exc:
        pytest.skip(f"kicad-cli unavailable: {exc}")


def _board(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for suf in (".kicad_pro", ".kicad_pcb"):
        shutil.copy(LPF.with_suffix(suf), folder / f"b{suf}")
    return folder / "b.kicad_pcb"


def _content(path: Path) -> dict[str, tuple[int, bytes]]:
    """Every member as ``(its number of lines, its bytes)``, without the lines that
    carry the time of the run.

    kicad-cli does not write a layer's features in the same order on every run, even
    alone (measured on 10.0.9: two exports of one board, one after the other, differ in
    the order of the pads in ``f.mask/features``). The symbol table of the layer and
    ``eda/data`` are numbered in that order. So those members are held to their number
    of lines, which a truncated or half-written one does not keep, and every other
    member to its bytes."""
    out = {}
    with zipfile.ZipFile(path) as zf:
        for n in zf.namelist():
            data = re.sub(rb"(?m)^(?:\s*\w+_DATE=|# \d{4}-).*$", b"", zf.read(n))
            ordered = n.endswith(("/features", "eda/data"))
            out[n] = (len(data.splitlines()), b"" if ordered else data)
    return out


@pytest.fixture(scope="module")
def alone(cli, tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("odb_alone")
    out = folder / "alone.zip"
    res = cli.export_odb(_board(folder), out)
    assert res.ok, res.stderr
    assert res.artifacts == [out]
    return out


def test_overlapping_exports_each_match_one_made_alone(cli, alone, tmp_path):
    boards = [_board(tmp_path / str(i)) for i in range(4)]
    want = _content(alone)
    for _ in range(3):
        with ThreadPoolExecutor(len(boards)) as pool:
            runs = list(pool.map(
                lambda pcb: cli.export_odb(pcb, pcb.with_suffix(".zip")), boards))
        for pcb, res in zip(boards, runs, strict=True):
            assert res.ok, res.stderr
            assert _content(pcb.with_suffix(".zip")) == want


def test_each_run_has_its_own_temporary_directory_and_it_is_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    seen = []

    def run(self, *args, tmp_dir):
        assert tmp_dir.is_dir()
        seen.append(tmp_dir)
        return CliResult(1, "", "no")

    monkeypatch.setattr(KiCadCli, "_run", run)
    for _ in range(2):
        assert not KiCadCli("kicad-cli").export_odb("b.kicad_pcb", tmp_path / "o.zip").ok
    assert len(set(seen)) == 2
    assert list((tmp_path / "tmp").iterdir()) == []


@pytest.mark.parametrize("compression", ["tgz", "none"])
def test_the_other_two_forms_are_read_too(cli, tmp_path, compression):
    out = tmp_path / "job"
    res = cli.export_odb(_board(tmp_path), out, compression=compression)
    assert res.ok, res.stderr
    job = odb_job.read_job(out)
    assert job["problems"] == [] and job["steps"] == ["PCB"] and job["layers"] > 4


def _without(src: Path, dst: Path, drop: str, *, empty: bool = False) -> None:
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w") as zout:
        assert drop in zin.namelist()
        for name in zin.namelist():
            if name != drop:
                zout.writestr(name, zin.read(name))
            elif empty:
                zout.writestr(name, b"")


@pytest.mark.parametrize("drop", [
    "misc/info", "matrix/matrix", "steps/pcb/profile", "steps/pcb/eda/data",
    "steps/pcb/netlists/cadnet/netlist", "steps/pcb/layers/f.cu/features",
    "steps/pcb/layers/f.cu/attrlist"])
def test_a_missing_file_is_a_problem(alone, tmp_path, drop):
    assert fi.check("odb", alone)["ok"]
    bad = tmp_path / "bad.zip"
    _without(alone, bad, drop)
    chk = fi.check("odb", bad)
    assert not chk["ok"] and drop in chk["problems"][0]


def test_an_empty_layer_file_is_a_problem(alone, tmp_path):
    bad = tmp_path / "bad.zip"
    _without(alone, bad, "steps/pcb/layers/b.cu/features", empty=True)
    assert "b.cu/features" in fi.check("odb", bad)["problems"][0]


def test_a_truncated_tgz_is_a_problem(alone, tmp_path):
    with zipfile.ZipFile(alone) as zf:
        zf.extractall(tmp_path / "odb")
    out = tmp_path / "job.tgz"
    with tarfile.open(out, "w:gz") as tar:
        tar.add(tmp_path / "odb", "odb")
    assert odb_job.read_job(out)["problems"] == []
    out.write_bytes(out.read_bytes()[:out.stat().st_size // 2])
    assert odb_job.read_job(out)["problems"]


def _fake(monkeypatch, write, stderr=""):
    """kicad-cli that exits 0 whatever ``write(out_file)`` left behind."""
    def run(self, *args, tmp_dir=None):
        write(Path(args[args.index("-o") + 1]))
        return CliResult(0, "", stderr, command=list(args))

    monkeypatch.setattr(KiCadCli, "_run", run)
    return KiCadCli("kicad-cli")


def test_exit_0_with_a_damaged_archive_is_a_failure(alone, tmp_path, monkeypatch):
    drop = "steps/pcb/netlists/cadnet/netlist"
    fake = _fake(monkeypatch, lambda out: _without(alone, out, drop))
    out = tmp_path / "o.zip"
    res = fi.export_kind(fake, "odb", "b.kicad_pcb", out)
    assert not res["ok"] and res["artifacts"] == []
    assert "damaged" in res["stderr"] and drop in res["stderr"]
    assert not out.exists()


def test_exit_0_with_a_logged_error_is_a_failure(alone, tmp_path, monkeypatch):
    line = "16:55:33: Error: can't open file 'f.cu/attrlist' (error 2: No such file)"
    fake = _fake(monkeypatch, lambda out: shutil.copy(alone, out), line)
    res = fake.export_odb("b.kicad_pcb", tmp_path / "o.zip")
    assert not res.ok and "can't open file" in res.stderr.splitlines()[0]


def test_a_warning_is_not_a_failure(alone, tmp_path, monkeypatch):
    fake = _fake(monkeypatch, lambda out: shutil.copy(alone, out),
                 "16:55:33: Warning: Legacy zone fill strategy is not supported anymore.")
    assert fake.export_odb("b.kicad_pcb", tmp_path / "o.zip").ok


def test_an_earlier_archive_is_not_taken_for_this_run(alone, tmp_path, monkeypatch):
    out = tmp_path / "o.zip"
    shutil.copy(alone, out)
    res = _fake(monkeypatch, lambda _: None).export_odb("b.kicad_pcb", out)
    assert not res.ok and not out.exists()
