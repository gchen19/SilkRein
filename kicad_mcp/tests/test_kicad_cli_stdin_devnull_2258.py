"""SR-2258 — every direct ``subprocess.run`` of kicad-cli passes ``stdin=DEVNULL``.

On Windows a child that inherits an invalid console stdin (a CI runner, pytest
capture, a service) dies at spawn with ``OSError [WinError 6] The handle is
invalid``; the netlist-partition check caught that and reported ``checked: False``
on every Windows build. ``cli.KiCadCli._run`` has always passed DEVNULL; these call
sites run kicad-cli themselves. The failure only reproduces on Windows, so this pins
the argument on every platform.

SR-2256 — the sweep below missed ``sch_gd/verification/netlist.py``, which spells
the command ``[KICAD_CLI, ...]`` (a module-level constant); the regex now accepts
that spelling too and the mock test covers ``_run_cli_netlist`` as well."""
from __future__ import annotations

import re
import subprocess
from itertools import pairwise

import pytest

from tests.util.product_tree import product_files


class _Spawned(Exception):
    pass


@pytest.fixture
def spy(monkeypatch):
    seen: list[dict] = []

    def fake_run(cmd, *a, **kw):
        seen.append(kw)
        raise _Spawned

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr("kicad_mcp.cli.find_kicad_cli", lambda: "kicad-cli")
    return seen


def test_the_three_netlist_exports_pass_devnull(spy, tmp_path):
    from kicad_mcp.authoring.netlist_partition import _export_netlist
    from kicad_mcp.authoring.pcb.schematic_parity_sync import export_netlist
    from kicad_mcp.authoring.sch_gd.verification.netlist import _run_cli_netlist
    for fn in (_export_netlist, export_netlist, _run_cli_netlist):
        with pytest.raises(_Spawned):
            fn(tmp_path / "x.kicad_sch")
        assert spy[-1].get("stdin") is subprocess.DEVNULL, fn.__qualname__


# A kicad-cli command list as these modules spell it: inline, or bound to ``cmd``
# just above the call (extraction/inspect.py, sch_gd/verification/netlist.py).
_KICAD_CLI = re.compile(r"\[\s*(cli|cli\.binary|_kicad_cli\(\)|KICAD_CLI)\s*,")
_CMD_IS_KICAD_CLI = re.compile(r"cmd\s*=\s*\[\s*(_kicad_cli\(\)|KICAD_CLI)\s*,")


def test_every_direct_kicad_cli_run_in_the_package_passes_devnull():
    # Source-level sweep, so a new call site that copies the old shape fails here
    # instead of on the Windows runner.
    offenders, found = [], 0
    for rel, py in product_files().items():         # moved code too (SR-3087)
        parts = py.read_text(encoding="utf-8").split("subprocess.run(")
        for before, chunk in pairwise(parts):
            head = chunk[:400]
            if not (_KICAD_CLI.match(head.lstrip()) or (
                    head.lstrip().startswith("cmd,")
                    and _CMD_IS_KICAD_CLI.search(before[-400:]))):
                continue
            found += 1
            if "stdin=subprocess.DEVNULL" not in head:
                offenders.append(f"{rel}: {head.splitlines()[0].strip()}")
    assert found >= 6, found          # the sweep still sees the call sites it guards
    assert not offenders, offenders
