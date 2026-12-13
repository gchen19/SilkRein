"""SR-2588 — IPC-2581, ODB++ and IPC-D-356 out of ``kicad-cli pcb export``.

Gerber + Excellon is a picture of the board; these three carry what the
picture leaves out:

``ipcd356``
    The IPC-D-356 bare-board electrical-test netlist: one record per pad and
    via with the net it belongs to. It is what a fab's flying-probe tester is
    programmed from, and the only file in the bundle that lets the fab check
    the copper it made against the designer's connectivity.
``ipc2581``
    One XML file with copper, stackup, drill, netlist and BOM.
``odb``
    An ODB++ job (zip): the same content as a directory tree with a ``matrix``.

Each export is followed by a structural check of the file KiCad wrote —
:func:`check` — so a zero-byte or truncated output is a failure here, not at
the fab. The check is on the FILE; it says nothing about the board (that is
``drc`` in the fab manifest).

IPC-D-356 has a 14-character net-name field. KiCad 10 keeps the LAST 14
characters of the upper-cased name and suffixes ``#n`` where two nets would
collide, so distinct nets stay distinct but the names a fab's report quotes
are not the schematic's. ``long_net_names`` in the check counts how many
names were cut.
"""
from __future__ import annotations

import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from silkroute.core import sexpr
from silkroute.core.cli import CliResult, KiCadCli

#: kind → file name inside a fab bundle. Also the order they are exported in.
BUNDLE_FILES: dict[str, str] = {
    "ipcd356": "board.d356",
    "ipc2581": "board.ipc2581.xml",
    "odb": "board.odb.zip",
}
KINDS: tuple[str, ...] = tuple(BUNDLE_FILES)

_D356_NAME_WIDTH = 14
_D356_NO_NET = "N/C"


def _unknown(kind: str) -> str:
    return f"unknown interchange kind {kind!r}; supported: {list(KINDS)}"


def default_filename(kind: str, stem: str) -> str:
    """File name the ``export`` tool gives ``kind`` for a board called ``stem``."""
    return f"{stem}{BUNDLE_FILES[kind].removeprefix('board')}"


def run(cli: KiCadCli, kind: str, pcb: Path | str, out_file: Path | str) -> CliResult:
    """Run the one ``kicad-cli pcb export <kind>`` for ``kind``."""
    if kind == "ipcd356":
        return cli.export_ipcd356(pcb, out_file)
    if kind == "ipc2581":
        return cli.export_ipc2581(pcb, out_file)
    if kind == "odb":
        return cli.export_odb(pcb, out_file)
    raise ValueError(_unknown(kind))


# --- board side --------------------------------------------------------------


def board_test_nets(pcb: Path | str) -> set[str]:
    """Names of the board's nets that own at least one pad or via — the nets
    an IPC-D-356 file has a record for. A net that is only tracks or a zone
    has no test point and is not in the file."""
    tree = sexpr.load(pcb)
    nets: set[str] = set()

    def _net(node: list) -> None:
        net = sexpr.first(node, "net")
        # ``(net 5 "GND")`` (≤ KiCad 9 boards) or ``(net "GND")``.
        if net is not None and len(net) > 1 and isinstance(net[-1], str) and net[-1]:
            nets.add(net[-1])

    for node in tree:
        tag = sexpr.tag_of(node)
        if tag == "via":
            _net(node)
        elif tag == "footprint":
            for pad in node:
                if sexpr.tag_of(pad) == "pad":
                    _net(pad)
    return nets


# --- file checks -------------------------------------------------------------


def check_ipcd356(path: Path | str, pcb: Path | str | None = None) -> dict[str, Any]:
    """Record census of an IPC-D-356 file and, given the board it came from,
    whether its net count is the board's."""
    records = 0
    nets: set[str] = set()
    unconnected = 0
    terminated = False
    for line in Path(path).read_text(errors="replace").splitlines():
        if line.startswith("999"):
            terminated = True
        # 3x7 = a test record (317 through hole / via, 327 SMD, 367 tooling hole).
        if len(line) < 3 or line[0] != "3" or line[2] != "7":
            continue
        records += 1
        name = line[3:3 + _D356_NAME_WIDTH].strip()
        if name == _D356_NO_NET or not name:
            unconnected += 1
        else:
            nets.add(name)
    out: dict[str, Any] = {
        "records": records,
        "net_count": len(nets),
        "unconnected_records": unconnected,
        "terminated": terminated,
    }
    problems = []
    if not records:
        problems.append("no test records")
    if not terminated:
        problems.append("no 999 end-of-file record (truncated?)")
    if pcb is not None:
        board = board_test_nets(pcb)
        out["board_net_count"] = len(board)
        out["long_net_names"] = sum(len(n) > _D356_NAME_WIDTH for n in board)
        if len(board) != len(nets):
            problems.append(
                f"{len(nets)} net(s) in the file but {len(board)} net(s) with a "
                f"pad or via on the board")
    out["problems"] = problems
    out["ok"] = not problems
    return out


def check_ipc2581(path: Path | str) -> dict[str, Any]:
    """Parse an IPC-2581 file as XML and read its revision and a census:
    steps, layers, components, BOM items and the distinct nets its copper
    features name."""
    try:
        root = ElementTree.parse(path).getroot()
    except (ElementTree.ParseError, OSError) as exc:
        return {"ok": False, "problems": [f"not well-formed XML: {exc}"]}

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    counts: dict[str, int] = {}
    nets: set[str] = set()
    for el in root.iter():
        name = local(el.tag)
        if name in ("Step", "Layer", "Component", "BomItem"):
            counts[name] = counts.get(name, 0) + 1
        elif name == "Set" and el.get("net"):
            nets.add(el.get("net"))
    out = {
        "root": local(root.tag),
        "revision": root.get("revision"),
        "steps": counts.get("Step", 0),
        "layers": counts.get("Layer", 0),
        "net_count": len(nets),
        "components": counts.get("Component", 0),
        "bom_items": counts.get("BomItem", 0),
    }
    problems = []
    if out["root"] != "IPC-2581":
        problems.append(f"root element is <{out['root']}>, not <IPC-2581>")
    if not out["steps"]:
        problems.append("no <Step> (no board content)")
    out["problems"] = problems
    out["ok"] = not problems
    return out


def check_odb(path: Path | str) -> dict[str, Any]:
    """Open an ODB++ zip and read its matrix: step names and layer count."""
    try:
        with zipfile.ZipFile(path) as zf:
            bad = zf.testzip()
            names = zf.namelist()
            matrix_name = next(
                (n for n in names if n == "matrix/matrix"
                 or (n.endswith("/matrix/matrix") and n.count("/") == 2)), None)
            matrix = zf.read(matrix_name).decode(errors="replace") if matrix_name else ""
    except (zipfile.BadZipFile, OSError) as exc:
        return {"ok": False, "problems": [f"not a readable zip: {exc}"]}
    steps: list[str] = []
    layers = 0
    block = None
    for raw in matrix.splitlines():
        line = raw.strip()
        if line.startswith("STEP"):
            block = "step"
        elif line.startswith("LAYER"):
            block = "layer"
            layers += 1
        elif line.startswith("NAME=") and block == "step":
            steps.append(line.split("=", 1)[1])
        elif line == "}":
            block = None
    out = {"entries": len(names), "matrix": matrix_name, "steps": steps,
           "layers": layers}
    problems = []
    if bad:
        problems.append(f"corrupt zip member {bad}")
    if not matrix_name:
        problems.append("no matrix/matrix in the archive")
    elif not steps or not layers:
        problems.append("matrix lists no step or no layer")
    out["problems"] = problems
    out["ok"] = not problems
    return out


def check(kind: str, path: Path | str, pcb: Path | str | None = None) -> dict[str, Any]:
    """Structural check of the file KiCad wrote for ``kind``. ``ok`` False
    with ``problems`` when it is missing, empty or malformed."""
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        return {"ok": False, "problems": [f"{path.name} is missing or empty"]}
    try:
        if kind == "ipcd356":
            return check_ipcd356(path, pcb)
        if kind == "ipc2581":
            return check_ipc2581(path)
        if kind == "odb":
            return check_odb(path)
    except Exception as exc:  # a check that crashed has not passed
        return {"ok": False,
                "problems": [f"check failed ({type(exc).__name__}: {exc})"]}
    raise ValueError(_unknown(kind))


# --- entry points ------------------------------------------------------------


def export_kind(cli: KiCadCli, kind: str, pcb: Path | str,
                out_file: Path | str) -> dict[str, Any]:
    """Export + check, as the ``export`` tool returns it: the kicad-cli result
    with a ``check`` block; ``ok`` is False when either failed."""
    res = run(cli, kind, pcb, out_file)
    out = res.to_dict()
    if res.ok:
        out["check"] = check(kind, out_file, pcb)
        out["ok"] = bool(out["check"]["ok"])
    return out


def add_to_package(pkg, cli: KiCadCli, pcb: Path, out: Path,
                   kinds: Iterable[str]) -> None:
    """``export_fab_package(interchange=[...])``: export each requested kind
    into the bundle, hash it into the manifest under its own category and
    record the checks on ``pkg.interchange``. An unknown kind warns; a failed
    export or a malformed file is an error."""
    from silkroute.fab.manufacturing import _expect_ok, _record

    requested = list(dict.fromkeys(kinds))
    unknown = [k for k in requested if k not in BUNDLE_FILES]
    if unknown:
        pkg.warnings.append(
            f"unknown interchange kinds {unknown}; supported: {list(KINDS)}")
    summary: dict[str, dict] = {}
    for kind in KINDS:
        if kind not in requested:
            continue
        path = out / BUNDLE_FILES[kind]
        if not _expect_ok(run(cli, kind, pcb, path), pkg, f"export_{kind}"):
            continue
        chk = check(kind, path, pcb)
        summary[kind] = {"file": BUNDLE_FILES[kind], **chk}
        if path.is_file():
            _record(pkg, path, kind)
        pkg.errors += [f"export_{kind}: {p}" for p in chk["problems"]]
    if summary:
        pkg.interchange = summary
