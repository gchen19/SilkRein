"""SR-1868 — the post-emit netlist-partition check.

An arm-E agent (SR-1814) changed the spacing of two `draw` poses and got a sheet
that was ERC-clean, scored 0 ``lethal_net_merge`` and returned ``ok: true`` with
+3V3_PI shorted into +5V: a ``place`` had landed one part's pin tip on a
foreign-net pin tip. Only an out-of-tree kicad-cli netlist comparison saw it.

That comparison is now part of every build. These tests pin the three things
it has to do, on a short drawn by hand so they do not depend on which emitter
mechanism produced one (the ``place`` mechanism itself is SR-1821's):

* a clean emit reports ``ok`` with every spec pin verified;
* a short is REPORTED by the check and REFUSED by the ``strict_net_merge``
  gate ``build_project`` runs;
* an unavailable kicad-cli is ``checked: False``, never a pass.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring import netlist_partition as NP
from kicad_mcp.authoring.emit_scans import _scan_netlist_partition
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.entry import build_sch
from kicad_mcp.authoring.sch_gd.verification.golden import load_spec

pytestmark = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

_FIXTURE = "rc_lowpass"          # R1.1 = V_IN, R1.2 = AIN (with C1.1, U1.1)


def _emit(tmp_path: Path) -> tuple[dict, Path, dict]:
    spec = load_spec(_FIXTURE)
    sch = tmp_path / f"{_FIXTURE}.kicad_sch"
    res = build_sch(spec, sch, preserve_edits=False, engine="sch_gd",
                    sch_gd_levers={"use_plan": True})
    return spec, sch, res


def _short_r1(sch: Path) -> None:
    """Draw a wire from R1's pin 1 tip to its pin 2 tip — V_IN onto AIN."""
    text = sch.read_text()
    m = re.search(
        r'\(symbol\s*\(lib_id "Device:R"\)\s*\(at ([\d.-]+) ([\d.-]+) (\d+)\)'
        r'(?:(?!\(symbol\s*\(lib_id).)*?\(property "Reference" "R1"', text, re.DOTALL)
    assert m, "R1 not found in the emitted sheet"
    x, y, rot = float(m.group(1)), float(m.group(2)), int(m.group(3))
    dx, dy = (0.0, 3.81) if rot in (0, 180) else (3.81, 0.0)   # Device:R pin tips
    wire = (f'\t(wire (pts (xy {x - dx:.4f} {y - dy:.4f}) (xy {x + dx:.4f} {y + dy:.4f}))\n'
            f'\t\t(stroke (width 0) (type default))\n'
            f'\t\t(uuid "11111111-2222-3333-4444-555555555555")\n\t)\n')
    head, sep, tail = text.rpartition("\t(sheet_instances")
    assert sep, "no (sheet_instances) block to insert before"
    sch.write_text(head + wire + sep + tail)


def test_clean_emit_reports_ok_and_verifies_every_pin(tmp_path):
    _spec, _sch, res = _emit(tmp_path)
    rep = res["netlist_partition"]
    assert rep == {"checked": True, "ok": True, "spec_nets": 3,
                   "merged": [], "split": [], "unverified_pins": 0}


def test_a_short_is_reported_and_refused(tmp_path):
    spec, sch, _res = _emit(tmp_path)
    _short_r1(sch)
    circuit = parse_spec(spec, strict=False)

    rep = NP.check_netlist_partition(sch, [(n.name, n.nodes) for n in circuit.nets])
    assert rep["checked"] and not rep["ok"]
    assert [m["spec_nets"] for m in rep["merged"]] == [["AIN", "V_IN"]]
    assert rep["merged"][0]["pins"]["V_IN"] == ["R1.1"]
    assert NP.partition_warnings(rep) and "short" in NP.partition_warnings(rep)[0]

    with pytest.raises(ValueError, match=r"AIN, V_IN are one net"):
        _scan_netlist_partition(sch, circuit, True)
    # report-only when the caller turned the gate off
    assert _scan_netlist_partition(sch, circuit, False) == rep
    # ...and a report build_sch already made is not recomputed, only judged
    with pytest.raises(ValueError):
        _scan_netlist_partition(tmp_path / "absent.kicad_sch", circuit, True,
                                precomputed=rep)


def test_unavailable_kicad_cli_is_not_a_pass(tmp_path, monkeypatch):
    spec, sch, _res = _emit(tmp_path)
    _short_r1(sch)

    def _absent():
        raise FileNotFoundError("kicad-cli")
    monkeypatch.setattr("kicad_mcp.cli.find_kicad_cli", _absent)
    circuit = parse_spec(spec, strict=False)
    rep = _scan_netlist_partition(sch, circuit, True)      # no oracle => no refusal
    assert rep["checked"] is False and "kicad-cli" in rep["reason"]
    assert "ok" not in rep
    assert NP.partition_warnings(rep)[0].startswith("netlist partition NOT checked")


# --- the pure comparison -----------------------------------------------------

_SPEC = [("A", [("R1", "1"), ("R2", "1")]), ("B", [("R1", "2"), ("C1", "1")]),
         ("P", [("J1", "1")])]


def _nl(**nets):
    return {k: frozenset(tuple(x.split(".")) for x in v) for k, v in nets.items()}


def test_compare_equal_partition_is_ok_whatever_the_names():
    rep = NP.compare_partition(_SPEC, _nl(n1=["R1.1", "R2.1"], n2=["R1.2", "C1.1"],
                                          n3=["J1.1"], unconnected=["U9.4"]))
    assert rep["ok"] and rep["unverified_pins"] == 0


def test_compare_names_a_merge():
    rep = NP.compare_partition(_SPEC, _nl(n1=["R1.1", "R2.1", "R1.2", "C1.1"],
                                          n3=["J1.1"]))
    assert not rep["ok"] and rep["split"] == []
    assert rep["merged"] == [{"emitted_net": "n1", "spec_nets": ["A", "B"],
                              "pins": {"A": ["R1.1", "R2.1"], "B": ["C1.1", "R1.2"]}}]


def test_compare_names_a_split():
    rep = NP.compare_partition(_SPEC, _nl(n1=["R1.1"], n1b=["R2.1"],
                                          n2=["R1.2", "C1.1"], n3=["J1.1"]))
    assert not rep["ok"] and rep["merged"] == []
    assert rep["split"] == [{"spec_net": "A", "groups": [["R1.1"], ["R2.1"]]}]


def test_compare_counts_a_pin_the_netlist_never_mentions_and_claims_nothing():
    rep = NP.compare_partition(_SPEC, _nl(n1=["R1.1", "R2.1"], n2=["R1.2"],
                                          n3=["J1.1"]))
    assert rep["ok"] and rep["unverified_pins"] == 1          # C1.1
