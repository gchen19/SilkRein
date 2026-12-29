"""#174 — the self-review scores the circuit KiCad reads, not the drawing extractor's guess.

* with kicad-cli: a hierarchy the extractor misreads (a sheet drawn twice, a nested
  sheet) is reviewed on KiCad's nets, and a declared consumer is still held against
  them; a sheet this project emitted keeps the drawing's spec;
* with hand-written netlists: which read is chosen, and what is carried over.
"""
from __future__ import annotations

import shutil
import xml.etree.ElementTree as ET

import pytest
from silkrein.authoring.review import render_markdown, self_review
from silkrein.authoring.review import circuit as mod
from silkrein.authoring.review.circuit import read_circuit
from silkrein.schematic.authoring.sch_extractor import extract_multi_sheet_spec

from tests.test_schematic_to_spec_157 import _project

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")


def _pins(spec):
    return {frozenset(map(tuple, n["nodes"])) for n in spec["nets"]}


def _claim(sch, ref, **props):
    """Write hidden properties on the symbol whose Reference is ``ref``."""
    text = sch.read_text()
    anchor = f'(property "Reference" "{ref}"'
    assert text.count(anchor) == 1
    extra = "".join(f'(property "{k}" "{v}" (at 0 0 0) (effects (font (size 1.27 1.27)) '
                    "(hide yes)))\n    " for k, v in props.items())
    sch.write_text(text.replace(anchor, extra + anchor))


# --- KiCad's own netlist ----------------------------------------------------------

@needs_cli
def test_a_misread_hierarchy_is_reviewed_on_kicads_nets(tmp_path):
    root = _project(tmp_path / "root")
    _claim(root.parent / "chan.kicad_sch", "R20", **{
        "Purpose": "series resistor", "MCP_NetConsumers:IN": "R20/1,R99/1"})
    spec = read_circuit(root)
    assert spec["_meta"]["nets_from"] == "kicad" and spec["_meta"]["netlist_checked"]
    assert {p["ref"] for p in spec["parts"]} == {
        "R1", "R10", "R20", "R11", "R12", "R21", "R22"}
    joined = frozenset({("R1", "1"), ("R10", "1"), ("R20", "1")})     # through both sheet pins
    assert joined in _pins(spec) and joined not in _pins(extract_multi_sheet_spec(root))
    assert {p["ref"]: p.get("purpose") for p in spec["parts"]}["R20"] == "series resistor"

    result = self_review(root.parent, skip_llm=True)
    assert result.ok and result.meta.nets_from == "kicad" and result.meta.netlist_checked
    assert "missed 5 part(s)" in result.meta.netlist_note
    rows = {m.observed.split(" (")[0] for m in result.mismatches}
    # R99 is on no net; R1 and R10 reach the net only through the sheet pins
    assert rows == {"endpoint R99/1 not in net's nodes", "net node R1/1 is undocumented",
                    "net node R10/1 is undocumented"}
    assert "**Nets from:** `kicad` (compared with KiCad's netlist)" in render_markdown(result)


@needs_cli
def test_an_emitted_sheet_keeps_the_drawing_read(tmp_path):
    from silkrein.authoring.authoring import build_project
    part = {"value": "10k", "footprint": "Resistor_SMD:R_0603_1608Metric", "symbol": "Device:R"}
    build_project({
        "parts": [{"ref": "R1", **part, "purpose": "pull-up"}, {"ref": "R2", **part}],
        "nets": [{"name": "SDA", "nodes": [["R1", "1"], ["R2", "1"]],
                  "driver": "R1/1", "consumers": ["R2/1"]}],
    }, tmp_path, project_name="demo")
    sch = tmp_path / "demo.kicad_sch"
    spec, drawing = read_circuit(sch), extract_multi_sheet_spec(sch)
    assert (spec["parts"], spec["nets"]) == (drawing["parts"], drawing["nets"])
    assert spec["_meta"]["nets_from"] == "drawing"
    assert spec["_meta"]["netlist_checked"] is True and spec["_meta"]["netlist_note"] is None


@needs_cli
def test_a_sheet_file_that_is_not_there_is_named(tmp_path):
    """kicad-cli exports what is left without an error, and the drawing read agrees with it."""
    root = _project(tmp_path / "root")
    (root.parent / "chan.kicad_sch").unlink()
    meta = read_circuit(root)["_meta"]
    assert meta["nets_from"] == "drawing" and meta["netlist_checked"]
    assert meta["netlist_note"] == ("1 sheet file(s) are not on disk, so their parts and nets "
                                    "were NOT reviewed: chan.kicad_sch")


# --- hand-written netlists ---------------------------------------------------------

def _drawn(monkeypatch, parts, nets, kicad):
    """``read_circuit`` of a drawing read as ``parts`` / ``nets`` against KiCad's ``kicad``."""
    refs = dict.fromkeys(r for pins in kicad.values() for r, _ in pins)
    comps = "".join(f'<comp ref="{r}"/>' for r in refs)
    body = "".join(f'<net name="{n}">' + "".join(f'<node ref="{r}" pin="{p}"/>' for r, p in pins)
                   + "</net>" for n, pins in kicad.items())
    nl = ET.fromstring(f"<export><components>{comps}</components><nets>{body}</nets></export>")
    monkeypatch.setattr(mod, "export_netlist", lambda _p: nl)
    monkeypatch.setattr(mod, "extract_multi_sheet_spec",
                        lambda _p: {"parts": parts, "nets": nets})
    monkeypatch.setattr(mod, "spec_from_netlist", lambda _p, _nl: {
        "parts": [{"ref": r} for r in refs],
        "nets": [{"name": n.removeprefix("/"), "nodes": [list(p) for p in pins]}
                 for n, pins in kicad.items()]})
    monkeypatch.setattr(mod, "sheet_files", lambda _p: {})
    return read_circuit("any.kicad_sch")


def test_a_multi_unit_part_with_the_right_nets_keeps_the_drawing(monkeypatch):
    """The drawing lists U1 once per unit; that is no reason to drop its spec."""
    parts = [{"ref": "U1", "at_mm": [1, 1]}, {"ref": "U1", "at_mm": [2, 2]}, {"ref": "R1"}]
    spec = _drawn(monkeypatch, parts, [{"name": "A", "nodes": [["U1", "1"], ["R1", "1"]]}],
                  {"/A": [("U1", "1"), ("R1", "1")]})
    assert spec["parts"] is parts and spec["_meta"]["nets_from"] == "drawing"


def test_intent_follows_the_part_and_the_net(monkeypatch):
    spec = _drawn(
        monkeypatch,
        [{"ref": "U1", "purpose": "amp", "at_mm": [1, 1]},
         {"ref": "U1", "purpose": "amp", "at_mm": [2, 2]}, {"ref": "R1", "decouples": "U1"}],
        [{"name": "OUT", "nodes": [["U1", "1"], ["R1", "1"]], "driver": "U1/1"},
         {"name": "OLD", "nodes": [["U1", "2"], ["R1", "2"]], "purpose": "same pins"},
         {"name": "IN", "nodes": [["U1", "3"], ["U1", "4"]], "consumers": ["U1/3"]}],
        {"/amp/OUT": [("U1", "1"), ("R1", "1"), ("R2", "1")],     # one more pin than drawn
         "/amp/NEW": [("U1", "2"), ("R1", "2")],
         "/a/IN": [("U1", "3"), ("R2", "2")], "/b/IN": [("U1", "4"), ("R2", "3")]})
    parts = {p["ref"]: p for p in spec["parts"]}
    assert parts["U1"] == {"ref": "U1", "purpose": "amp"}         # its two positions disagree
    assert parts["R1"]["decouples"] == "U1" and parts["R2"] == {"ref": "R2"}
    nets = {n["name"]: n for n in spec["nets"]}
    assert nets["amp/OUT"]["driver"] == "U1/1"
    assert nets["amp/NEW"]["purpose"] == "same pins"
    # IN is two nets: the claim goes on neither, and the note says so
    assert "consumers" not in nets["a/IN"] and "consumers" not in nets["b/IN"]
    assert "1 drawn net(s) match no net of KiCad's and were NOT reviewed: IN" in (
        spec["_meta"]["netlist_note"])


def test_a_claim_needs_a_shared_pin_and_a_slash_in_a_label_is_read(monkeypatch):
    spec = _drawn(
        monkeypatch, [{"ref": "R1"}, {"ref": "R2"}, {"ref": "R3"}],
        [{"name": "EN", "nodes": [["R1", "1"]], "consumers": ["R1/1"]},
         {"name": "SPI{slash}CLK", "nodes": [["R3", "1"]], "driver": "R3/1"}],
        # the drawn EN also carries the label PWR_EN; /b/EN is another net
        {"/PWR_EN": [("R1", "1"), ("R2", "1")], "/b/EN": [("R2", "2"), ("R3", "2")],
         "/a/SPI/CLK": [("R3", "1"), ("R1", "2")]})
    nets = {n["name"]: n for n in spec["nets"]}
    assert "consumers" not in nets["b/EN"] and "consumers" not in nets["PWR_EN"]
    assert nets["a/SPI/CLK"]["driver"] == "R3/1"
    assert spec["_meta"]["netlist_note"].endswith("were NOT reviewed: EN")


def test_an_empty_netlist_does_not_empty_the_review(monkeypatch):
    parts = [{"ref": "R1"}, {"ref": "R2"}]
    spec = _drawn(monkeypatch, parts, [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]}], {})
    assert spec["parts"] is parts
    assert spec["_meta"]["nets_from"] == "drawing" and spec["_meta"]["netlist_checked"] is False
    assert "it lists no parts" in spec["_meta"]["netlist_note"]


def test_no_netlist_reviews_the_drawing_and_says_it_is_unchecked(tmp_path, monkeypatch):
    def gone(_path):
        msg = "kicad-cli not found (test)"
        raise RuntimeError(msg)
    monkeypatch.setattr(mod, "export_netlist", gone)
    root = _project(tmp_path / "root")
    result = self_review(root.parent, skip_llm=True)
    assert result.ok and result.meta.nets_from == "drawing"
    assert result.meta.netlist_checked is False
    assert "kicad-cli not found (test)" in result.meta.netlist_note
    assert "NOT compared with KiCad's netlist" in render_markdown(result)
