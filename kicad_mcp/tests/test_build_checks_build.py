"""#366 — what a real build says it checked, held against the files it delivered."""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest
from silkroute.authoring.authoring import build_checks, project_builder
from silkroute.authoring.authoring.emit_scans import EmitBlockRefusal
from silkroute.core.cli import CliResult, KiCadCli

DATASETS = Path(__file__).parent / "datasets"
STRICT = dict.fromkeys(("strict_wire_on_pin", "strict_net_merge", "strict_visual_short",
                        "strict_wire_on_body"), True)
SPEC = json.loads(
    (DATASETS / "hand_authored_references" / "led_single_sink" / "spec.json").read_text())


@pytest.fixture(scope="module", autouse=True)
def _needs_kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")


def _build(spec, out, **kw) -> dict:
    return project_builder.build_project(copy.deepcopy(spec), out, project_name="p",
                                         strict_footprints=False, **kw)


@pytest.mark.parametrize("path", [
    "hand_authored_references/led_single_sink/spec.json",
    "hand_authored_references/rc_lowpass/spec.json",
    "cross_sheet/two_sheet_signal_clean.spec.json"])
def test_the_delivered_schematic_is_checked(tmp_path, path):
    r = _build(json.loads((DATASETS / path).read_text()), tmp_path)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert r["ok"] is True and r["scans_unchecked"] == []
    assert "selection_unmeasured" not in r
    assert r["netlist_partition"]["checked"] and r["netlist_partition"]["ok"]
    assert r["spec_check"]["checked"] is True
    erc = r["schematic_erc"]
    assert erc["checked"] is True and erc["errors"] == 0 and erc["errors_by_type"] == {}
    assert sum(erc["by_type"].values()) == erc["warnings"]
    # the report is of the files on disk, and asking left nothing beside them
    assert build_checks.schematic_erc(r["files"]["sch"]) == erc
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before
    assert not list(tmp_path.glob("*.erc.json"))
    assert not [w for w in r["warnings"] if w.startswith(("spec ", "schematic ERC",
                                                          "NOT CHECKED"))]


def test_a_spec_mistake_is_warned_and_does_not_stop_the_build(tmp_path):
    spec = copy.deepcopy(SPEC)
    led = next(p["ref"] for p in spec["parts"] if "LED" in str(p.get("symbol")))
    spec["parts"][0]["vlaue"] = "x"
    for net in spec["nets"]:                                  # turn the LED round
        for node in net["nodes"]:
            if node[0] == led:
                node[1] = {"1": "2", "2": "1"}[str(node[1])]
    r = _build(spec, tmp_path / "typo")
    said = [w for w in r["warnings"] if w.startswith("spec ")]
    assert r["ok"] is True
    assert any("spec.unknown_key" in w and "Did you mean 'value'?" in w for w in said), said
    assert any("parts.polarity_suspect" in w for w in said), said
    assert all(f["severity"] != "info" for f in r["spec_check"]["findings"])
    # the rest of the check's warnings stay in ``spec_check``, out of the build's list
    quiet = {f["rule"] for f in r["spec_check"]["findings"]} - build_checks.LOUD_RULES
    assert not [w for w in said if any(f"({rule})" in w for rule in quiet)]
    # and the misspelt key changed nothing that was drawn
    del spec["parts"][0]["vlaue"]
    clean = _build(spec, tmp_path / "clean")
    for key in ("sch", "pcb", "pro"):
        assert Path(r["files"][key]).read_bytes() == Path(clean["files"][key]).read_bytes()


def test_a_broken_foreign_sheet_is_reported_and_never_refuses(tmp_path):
    (tmp_path / "old.kicad_sch").write_text("(kicad_sch (version 20250114")
    r = _build(SPEC, tmp_path, **STRICT)
    assert r["ok"] is True
    assert {r["scan"] for r in r["scans_unchecked"]} == {
        "lethal_wire_on_pin", "lethal_net_merge", "lethal_visual_short",
        "lethal_wire_on_body", "lethal_other", "wire_across_flags", "stacked_symbols"}
    assert {(r["sheet"], r["built"]) for r in r["scans_unchecked"]} == {("old.kicad_sch", False)}
    assert len([w for w in r["warnings"] if w.startswith("NOT CHECKED: old.kicad_sch")]) == 1


def _break_the_sheet(monkeypatch):
    """The build's own sheet, cut short after the board tail has read it."""
    real = project_builder._emit_kept_board

    def cut(kept, opts, circuit, rules, *a, **k):
        board = real(kept, opts, circuit, rules, *a, **k)
        sheet = rules.out / "p.kicad_sch"
        sheet.write_bytes(sheet.read_bytes()[:400])
        return board
    monkeypatch.setattr(project_builder, "_emit_kept_board", cut)


def test_an_unreadable_sheet_of_this_build_refuses_under_a_gate(tmp_path, monkeypatch):
    _break_the_sheet(monkeypatch)
    with pytest.raises(EmitBlockRefusal, match="could not read 1 emitted sheet") as exc:
        _build(SPEC, tmp_path, **STRICT)
    assert exc.value.stage == "lethal_wire_on_pin"
    assert exc.value.files["sch"] == str(tmp_path / "p.kicad_sch")


def test_a_rebuild_over_a_cut_off_sheet_draws_it_again(tmp_path):
    """The edit report reads the sheet before the build does; one it cannot parse is
    a sheet with nothing to report, not a crash."""
    first = _build(SPEC, tmp_path)
    sheet = Path(first["files"]["sch"])
    whole = sheet.read_bytes()
    sheet.write_bytes(whole[:400])
    r = _build(SPEC, tmp_path)
    assert r["ok"] is True and r["scans_unchecked"] == [] and sheet.read_bytes() == whole


def test_an_unreadable_sheet_of_this_build_is_reported_without_a_gate(tmp_path, monkeypatch):
    _break_the_sheet(monkeypatch)
    r = _build(SPEC, tmp_path, **dict.fromkeys(STRICT, False))
    assert {row["built"] for row in r["scans_unchecked"]} == {True}
    assert r["schematic_erc"]["checked"] is False
    assert [w for w in r["warnings"] if w.startswith("schematic ERC NOT checked")]


# --- the ERC report ------------------------------------------------------------------

def _erc_of(monkeypatch, result) -> dict:
    def erc(self, sch, report_path=None, severity="all"):
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(KiCadCli, "erc", erc)
    return build_checks.schematic_erc("x.kicad_sch")


def _violation(kind: str, severity: str, **more) -> dict:
    return {"type": kind, "severity": severity, "items": [], **more}


def test_errors_are_counted_by_type_and_warned_in_one_line(monkeypatch):
    got = _erc_of(monkeypatch, CliResult(0, "", "", report={"sheets": [
        {"path": "/", "violations": [_violation("pin_to_pin", "error"),
                                     _violation("isolated_pin_label", "warning")]},
        {"path": "/a", "violations": [_violation("pin_to_pin", "error"),
                                      _violation("pin_to_pin", "error", excluded=True)]}]}))
    assert got == {"checked": True, "errors": 2, "warnings": 1,
                   "by_type": {"isolated_pin_label": 1, "pin_to_pin": 2},
                   "errors_by_type": {"pin_to_pin": 2}}
    (line,) = build_checks.erc_warnings(got)
    assert "2 error(s)" in line and "pin_to_pin x2" in line and "isolated" not in line


@pytest.mark.parametrize(("answer", "reason", "warned"), [
    (FileNotFoundError("no kicad-cli"), "not found", False),
    (CliResult(124, "", "timed out after 1 s"), "timed out", True),
    (CliResult(3, "Failed to load schematic", ""), "Failed to load", True),
    (CliResult(0, "", "", report={"sheets": [{"violations": [7]}]}), "could not be read", True),
    (OSError("launch"), "launch", True)])
def test_no_erc_answer_is_not_a_clean_one(monkeypatch, answer, reason, warned):
    got = _erc_of(monkeypatch, answer)
    assert got["checked"] is False and reason in got["reason"]
    assert "errors" not in got
    assert bool(build_checks.erc_warnings(got)) is warned


def test_a_real_open_is_an_erc_error(tmp_path):
    """The control for the zeros above: the delivered sheet with its wires taken out."""
    r = _build(SPEC, tmp_path)
    sheet = Path(r["files"]["sch"])
    text, n = re.subn(r"\n\t\(wire\b.*?\n\t\)", "", sheet.read_text(), flags=re.DOTALL)
    assert n > 0
    sheet.write_text(text)
    got = build_checks.schematic_erc(sheet)
    assert got["checked"] is True and got["errors"] > 0, got


# --- the spec check ------------------------------------------------------------------

def test_a_spec_check_that_crashes_or_has_no_dict_is_said(monkeypatch):
    import silkroute.authoring.authoring.spec_check as sc

    def boom(*_a, **_k):
        msg = "no"
        raise RuntimeError(msg)
    monkeypatch.setattr(sc, "check_spec", boom)
    got = build_checks.spec_check_report({"parts": [], "nets": []})
    assert got["checked"] is False and "RuntimeError: no" in got["reason"]
    assert build_checks.spec_check_warnings(got) == [got["reason"]]
    got = build_checks.spec_check_report(object())
    assert got["checked"] is False and "not a dict" in got["reason"]
    assert build_checks.spec_check_warnings(got) == []


def test_a_board_only_build_has_the_spec_check_and_no_sheet_keys(tmp_path):
    r = _build(SPEC, tmp_path, schematic=False)
    assert r["spec_check"]["checked"] is True
    assert not {"schematic_erc", "scans_unchecked"} & set(r)


@pytest.mark.parametrize("net", [{"direction": {"zz": "out"}}, {"net_style": "local"}])
def test_a_board_only_build_says_nothing_of_the_sheets(tmp_path, net):
    """Both nets are errors on a drawn sheet; a build that draws none goes through."""
    from silkroute.authoring.authoring.spec_check import SHEET_ONLY_RULES
    spec = {"parts": [{"ref": f"R{i}", "value": "1k", "footprint": "0603", "sheet": sheet,
                       "at_mm": [40 + 20 * i, 50], "vlaue": "x"}
                      for i, sheet in enumerate("aab", 1)],
            "nets": [{"name": "A", "nodes": [[f"R{i}", "1"] for i in (1, 2, 3)], **net},
                     {"name": "GND", "nodes": [[f"R{i}", "2"] for i in (1, 2, 3)]}]}
    assert build_checks.spec_check_report(spec)["counts"]["by_severity"]["error"] == 1
    r = _build(spec, tmp_path, schematic=False)
    said = [w for w in r["warnings"] if w.startswith("spec ")]
    assert r["ok"] is True and len(said) == 1 and "spec.unknown_key" in said[0], said
    counts = r["spec_check"]["counts"]
    assert not SHEET_ONLY_RULES & set(counts["by_rule"])
    assert counts["by_severity"]["error"] == 0


def test_a_circuit_object_has_no_keys_to_check(tmp_path):
    from silkroute.parts.authoring.pcb.spec_parse import parse_spec
    circuit = parse_spec(copy.deepcopy(SPEC), strict=False)
    r = project_builder.build_project(circuit, tmp_path, project_name="p", schematic=False)
    assert r["spec_check"]["checked"] is False
