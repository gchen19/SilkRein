"""SR-336 v1: opt-in per-pad net-name silkscreen labels on the PCB emitter.

Covers:
  * default builds emit no ``gr_text`` pin labels (byte-identical opt-out),
  * per-part ``label_pins: true`` emits one F.SilkS text per NETTED pad with
    the pad's net name (un-netted pads skipped),
  * build-level ``silk_label_pins="connectors"`` selects J-prefix refs and
    ``role == "connector"`` parts only; ``"all"`` selects everything,
  * ``pin_labels`` per-pad override (mapping + list-of-dicts spec forms),
  * placement lands outside the pad on the side away from the centroid,
  * determinism, invalid-mode rejection, and a kicad-cli DRC run on the
    labeled fixture (no new actionable violations vs the unlabeled build).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb, parse_spec
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


# J1 is a 1x3 horizontal row (TO-220 stand-in for a 3-pin breakout header:
# all pads collinear, like the pin headers of issue SR-336). U1 is a SOIC-8
# with two netted pads and six floating ones.
HEADER_SPEC = {
    "parts": [
        {"ref": "J1", "value": "HDR-3", "footprint": "TO-220",
         "at_mm": [100, 50]},
        {"ref": "U1", "value": "NE555", "footprint": "SOIC-8",
         "at_mm": [100, 70]},
    ],
    "nets": [
        {"name": "VCC", "nodes": [["J1", "1"], ["U1", "8"]]},
        {"name": "GND", "nodes": [["J1", "2"], ["U1", "1"]]},
        {"name": "OUT", "nodes": [["J1", "3"]]},
    ],
}

GR_TEXT_RE = re.compile(
    r'\(gr_text "([^"]*)"\s*\(at (-?[\d.]+) (-?[\d.]+)(?: (-?[\d.]+))?\)'
    r'\s*\(layer "([^"]+)"\)',
)


def _with(spec: dict, **part_overrides_by_ref) -> dict:
    """Deep-copy ``spec`` with per-part field overrides keyed by ref."""
    import copy
    out = copy.deepcopy(spec)
    for part in out["parts"]:
        for k, v in part_overrides_by_ref.get(part["ref"], {}).items():
            part[k] = v
    return out


def _labels(pcb_path: Path) -> list[tuple[str, float, float, float, str]]:
    """(text, x, y, angle, layer) for every gr_text in the emitted board."""
    text = pcb_path.read_text()
    return [(m.group(1), float(m.group(2)), float(m.group(3)),
             float(m.group(4) or 0.0), m.group(5))
            for m in GR_TEXT_RE.finditer(text)]


# --- default off -------------------------------------------------------------


def test_default_build_emits_no_pin_labels(tmp_path: Path):
    out = tmp_path / "plain.kicad_pcb"
    res = build_pcb(HEADER_SPEC, out)
    assert res["ok"]
    assert "gr_text" not in out.read_text()
    assert "silk_pin_labels" not in res


# --- per-part label_pins -----------------------------------------------------


def test_label_pins_per_part_emits_net_names(tmp_path: Path):
    out = tmp_path / "hdr.kicad_pcb"
    spec = _with(HEADER_SPEC, J1={"label_pins": True})
    res = build_pcb(spec, out)
    labels = _labels(out)
    assert res["silk_pin_labels"] == 3
    assert [l[0] for l in labels] == ["VCC", "GND", "OUT"]
    assert all(l[4] == "F.SilkS" for l in labels)
    # U1 was not selected — none of its net texts appear twice.
    assert len(labels) == 3


def test_label_pins_skips_unnetted_pads(tmp_path: Path):
    out = tmp_path / "unnetted.kicad_pcb"
    spec = _with(HEADER_SPEC, U1={"label_pins": True})
    build_pcb(spec, out)
    labels = _labels(out)
    # U1 has 8 pads but only pads 1 (GND) and 8 (VCC) carry nets.
    assert sorted(l[0] for l in labels) == ["GND", "VCC"]


def test_label_placement_outside_pad_away_from_centroid(tmp_path: Path):
    out = tmp_path / "place.kicad_pcb"
    spec = _with(HEADER_SPEC, J1={"label_pins": True},
                 U1={"label_pins": True})
    build_pcb(spec, out)
    labels = _labels(out)
    # Emission order: J1's 3 pads (VCC/GND/OUT), then U1's (GND, VCC).
    j1 = {l[0]: l for l in labels[:3]}
    u1 = {l[0]: l for l in labels[3:]}
    assert sorted(j1) == ["GND", "OUT", "VCC"] and sorted(u1) == ["GND", "VCC"]
    # J1 (row at y=50): labels go BELOW the row (y > pad y + pad half-height)
    # — the ref designator's default slot is above.
    for name in ("VCC", "GND", "OUT"):
        assert j1[name][2] > 50 + 1.2, name
    # J1 row labels read vertically (baseline along the outward direction,
    # flipped into the readable bottom-to-top band).
    assert j1["OUT"][3] == 90.0
    # U1 (SOIC-8 at x=100): pad 1 sits on the LEFT column (x = 100 - 2.7),
    # so its GND label lands further left; pad 8 on the right lands further
    # right. Horizontal baseline for the left/right fan-out.
    assert u1["GND"][1] < 100 - 2.7 and u1["GND"][3] == 0.0
    assert u1["VCC"][1] > 100 + 2.7 and u1["VCC"][3] == 0.0


# --- build-level modes -------------------------------------------------------


def test_connectors_mode_selects_j_prefix_and_connector_role(tmp_path: Path):
    out = tmp_path / "conn.kicad_pcb"
    res = build_pcb(HEADER_SPEC, out, silk_label_pins="connectors")
    labels = _labels(out)
    # Only J1's three pads — U1 (a "U" ref, no connector role) is skipped.
    assert res["silk_pin_labels"] == 3
    assert [l[0] for l in labels] == ["VCC", "GND", "OUT"]

    # role == "connector" pulls a non-J ref into the selection.
    out2 = tmp_path / "conn_role.kicad_pcb"
    spec = _with(HEADER_SPEC, U1={"role": "connector"})
    res2 = build_pcb(spec, out2, silk_label_pins="connectors")
    assert res2["silk_pin_labels"] == 5  # J1's 3 + U1's 2 netted pads


def test_all_mode_labels_every_part(tmp_path: Path):
    out = tmp_path / "all.kicad_pcb"
    res = build_pcb(HEADER_SPEC, out, silk_label_pins="all")
    assert res["silk_pin_labels"] == 5
    assert sorted(l[0] for l in _labels(out)) == \
        ["GND", "GND", "OUT", "VCC", "VCC"]


def test_invalid_mode_raises(tmp_path: Path):
    with pytest.raises(ValueError, match="silk_label_pins"):
        build_pcb(HEADER_SPEC, tmp_path / "bad.kicad_pcb",
                  silk_label_pins="headers")


# --- per-pad overrides -------------------------------------------------------


def test_pin_label_override_mapping_form(tmp_path: Path):
    out = tmp_path / "ovr.kicad_pcb"
    spec = _with(HEADER_SPEC, J1={"label_pins": True,
                                  "pin_labels": {"1": "5V"}})
    build_pcb(spec, out)
    assert [l[0] for l in _labels(out)] == ["5V", "GND", "OUT"]


def test_pin_label_override_list_form(tmp_path: Path):
    spec = _with(HEADER_SPEC,
                 J1={"pin_labels": [{"pad": "1", "label": "5V"},
                                    {"pad": "3", "label": "PWM"}]})
    circuit = parse_spec(spec)
    j1 = next(p for p in circuit.parts if p.ref == "J1")
    assert j1.pin_labels == {"1": "5V", "3": "PWM"}

    out = tmp_path / "ovr_list.kicad_pcb"
    spec2 = _with(spec, J1={"label_pins": True})
    build_pcb(spec2, out)
    assert [l[0] for l in _labels(out)] == ["5V", "GND", "PWM"]


def test_pin_label_override_rejects_bad_shapes():
    with pytest.raises(ValueError, match="pin_labels"):
        parse_spec(_with(HEADER_SPEC, J1={"pin_labels": "5V"}))
    with pytest.raises(ValueError, match="pin_labels"):
        parse_spec(_with(HEADER_SPEC, J1={"pin_labels": [{"pad": "1"}]}))
    with pytest.raises(ValueError, match="duplicate"):
        parse_spec(_with(HEADER_SPEC, J1={
            "pin_labels": [{"pad": "1", "label": "A"},
                           {"pad": "1", "label": "B"}]}))


# --- determinism -------------------------------------------------------------


def test_labeled_build_is_deterministic(tmp_path: Path):
    a = tmp_path / "a.kicad_pcb"
    b = tmp_path / "b.kicad_pcb"
    spec = _with(HEADER_SPEC, J1={"label_pins": True})
    build_pcb(spec, a, silk_label_pins="all")
    build_pcb(spec, b, silk_label_pins="all")
    assert a.read_bytes() == b.read_bytes()


# --- DRC ---------------------------------------------------------------------


def _drc_violation_kinds(report: dict) -> list[str]:
    return sorted(v.get("type", "?") for v in report.get("violations", []))


def test_drc_delta_no_new_actionable_violations(cli: KiCadCli, tmp_path: Path):
    """kicad-cli DRC: labels add no violations vs the unlabeled build.

    ``silk_over_copper`` is suppressed to cosmetic via project
    ``rule_severities`` in the full-bundle path; here (bare .kicad_pcb, no
    .kicad_pro) we compare violation KINDS before/after so any silk-induced
    actionable finding shows as a delta.
    """
    plain = tmp_path / "plain.kicad_pcb"
    labeled = tmp_path / "labeled.kicad_pcb"
    build_pcb(HEADER_SPEC, plain)
    build_pcb(HEADER_SPEC, labeled, silk_label_pins="all")

    res_plain = cli.drc(plain, report_path=tmp_path / "plain.json",
                        schematic_parity=False)
    res_labeled = cli.drc(labeled, report_path=tmp_path / "labeled.json",
                          schematic_parity=False)
    assert res_plain.returncode == 0, res_plain.stderr
    assert res_labeled.returncode == 0, res_labeled.stderr
    assert res_plain.report is not None and res_labeled.report is not None

    before = _drc_violation_kinds(res_plain.report)
    after = _drc_violation_kinds(res_labeled.report)
    assert after == before, f"labels changed DRC violations: {before} -> {after}"
    # Unconnected-items delta is also zero — silk text touches no copper.
    assert (len(res_labeled.report.get("unconnected_items", []))
            == len(res_plain.report.get("unconnected_items", [])))
