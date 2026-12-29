"""An ODB++ export that no other run can damage, and that says so when it is damaged (#800).

``kicad-cli pcb export odb`` builds the job as a directory tree, zips that tree and
deletes it. The tree is always ``<temporary directory>/kicad/odb``: a fixed name, so
two runs at once write into, zip and delete the same one. Both usually exit 0; the
archives come out with files missing.

* :func:`export` gives each run a temporary directory of its own, which moves the
  tree. There is no lock: runs do not wait for each other, and a killed one leaves
  nothing that a later one could trip over.
* :func:`read_job` checks what was written. kicad-cli logs a file it could not write
  and still exits 0, so its exit code is not evidence that the job is whole.
"""
from __future__ import annotations

import re
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .cli import CliResult, KiCadCli

#: Files KiCad 10 writes, never empty, into every job and into every step of it.
_JOB_FILES = ("misc/info", "fonts/standard")
_STEP_FILES = ("stephdr", "profile", "eda/data", "netlists/cadnet/netlist")
_MATRIX = "matrix/matrix"
_MAX_NAMED = 5
#: How wxWidgets logs a failed file operation. No sound export prints one.
_ERROR_LINE = re.compile(r"^(?:[\d:]+\s*(?:[AP]M)?: )?Error: .*$", re.MULTILINE)


def export(cli: KiCadCli, pcb: Path | str, out_file: Path | str, *,
           compression: str = "zip", units: str = "mm") -> CliResult:
    """Run the export in a temporary directory of its own and check the job.

    A damaged job is a failed result (``returncode`` 1, the reason first in
    ``stderr``). A damaged archive is deleted, and an archive from an earlier run is
    deleted before this one starts, so neither can be taken for this run's output.
    An uncompressed job is a directory the caller may share; it is left in place."""
    out_file = Path(out_file)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    if out_file.is_file():
        out_file.unlink()
    with tempfile.TemporaryDirectory(prefix="silkrein_odb_",
                                     ignore_cleanup_errors=True) as tmp:
        res = cli._run("pcb", "export", "odb", str(pcb), "-o", str(out_file),
                       "--compression", compression, "--units", units,
                       tmp_dir=Path(tmp))
    if not res.ok:
        return res
    problems = [m.group(0).strip()
                for m in _ERROR_LINE.finditer(f"{res.stdout}\n{res.stderr}")]
    problems += read_job(out_file)["problems"]
    if problems:
        if out_file.is_file():
            out_file.unlink()
        res.returncode = 1
        res.stderr = (f"kicad-cli exited 0 but the ODB++ job is damaged: "
                      f"{_some(problems)}\n{res.stderr}")
        return res
    res.artifacts = [out_file]
    return res


def _some(items: list[str]) -> str:
    more = f" (+{len(items) - _MAX_NAMED} more)" if len(items) > _MAX_NAMED else ""
    return "; ".join(items[:_MAX_NAMED]) + more


def read_job(path: Path | str) -> dict[str, Any]:
    """Census of an ODB++ job (zip, tgz or directory) and what is wrong with it.

    ``problems`` is empty when every member reads back, the matrix lists a step and
    a layer, and each step and layer it lists has its files."""
    path = Path(path)
    try:
        sizes, matrix_name, matrix = _members(path)
    except (zipfile.BadZipFile, tarfile.TarError, EOFError, OSError) as exc:
        return {"entries": 0, "matrix": None, "steps": [], "layers": 0,
                "problems": [f"not a readable ODB++ job: {exc}"]}
    steps, layers = _matrix_rows(matrix)
    problems: list[str] = []
    if matrix_name is None:
        problems.append("no matrix/matrix in the job")
    elif not steps or not layers:
        problems.append("matrix lists no step or no layer")
    else:
        root = matrix_name.removesuffix(_MATRIX)
        missing = [n for n in _expected(steps, layers) if not sizes.get(root + n)]
        # KiCad leaves a layer's attribute list empty, but always writes it.
        missing += [n for n in _attribute_lists(steps, layers) if root + n not in sizes]
        if missing:
            problems.append(f"{len(missing)} file(s) missing or empty: {_some(missing)}")
    return {"entries": len(sizes), "matrix": matrix_name, "steps": steps,
            "layers": len(layers), "problems": problems}


def _matrix_member(names: list[str]) -> str | None:
    """The job's matrix: at the top, or under one directory (KiCad's tgz)."""
    return next((n for n in names if n == _MATRIX
                 or (n.endswith("/" + _MATRIX) and n.count("/") == 2)), None)


def _members(path: Path) -> tuple[dict[str, int], str | None, str]:
    """``(size per member, matrix member, matrix text)``, every member read."""
    if path.is_dir():
        files = {p.relative_to(path).as_posix(): p
                 for p in path.rglob("*") if p.is_file()}
        name = _matrix_member(list(files))
        return ({n: p.stat().st_size for n, p in files.items()}, name,
                files[name].read_text(errors="replace") if name else "")
    if not zipfile.is_zipfile(path) and tarfile.is_tarfile(path):
        with tarfile.open(path) as tar:
            data = {m.name.removeprefix("./"): tar.extractfile(m).read()
                    for m in tar.getmembers() if m.isfile()}
        name = _matrix_member(list(data))
        return ({n: len(b) for n, b in data.items()}, name,
                data[name].decode(errors="replace") if name else "")
    with zipfile.ZipFile(path) as zf:
        bad = zf.testzip()
        if bad:
            msg = f"corrupt zip member {bad}"
            raise zipfile.BadZipFile(msg)
        name = _matrix_member(zf.namelist())
        return ({i.filename: i.file_size for i in zf.infolist()}, name,
                zf.read(name).decode(errors="replace") if name else "")


def _matrix_rows(matrix: str) -> tuple[list[str], list[tuple[str, str]]]:
    """Step names, and ``(layer name, layer type)``, in matrix order."""
    steps: list[str] = []
    layers: list[tuple[str, str]] = []
    for kind, body in re.findall(r"^(STEP|LAYER)\s*\{(.*?)^\}", matrix,
                                 re.MULTILINE | re.DOTALL):
        row = dict(line.strip().split("=", 1) for line in body.splitlines()
                   if "=" in line)
        if kind == "STEP":
            steps.append(row.get("NAME", ""))
        else:
            layers.append((row.get("NAME", ""), row.get("TYPE", "")))
    return steps, layers


def _expected(steps: list[str], layers: list[tuple[str, str]]) -> list[str]:
    """Members that must be there and not empty (names are lower-case on disk)."""
    names = list(_JOB_FILES)
    for step in steps:
        base = f"steps/{step.lower()}"
        names += [f"{base}/{f}" for f in _STEP_FILES]
        for layer, kind in layers:
            names.append(f"{base}/layers/{layer.lower()}/features")
            if kind == "DRILL":
                names.append(f"{base}/layers/{layer.lower()}/tools")
    return names


def _attribute_lists(steps: list[str], layers: list[tuple[str, str]]) -> list[str]:
    return [f"steps/{step.lower()}/layers/{layer.lower()}/attrlist"
            for step in steps for layer, _ in layers]
