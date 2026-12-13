"""SR-2727 — an ``F&B.Cu`` NPTH pad has a hole on the inner layers too.

kicad-cli 10.0.0 loads ``(pad "" np_thru_hole … (layers "F&B.Cu" "*.Mask"))`` from a
format-20241229 board with no inner-layer hole: the filler pours In1/In2 straight
across it and DRC says nothing. Its own save writes the pad as ``*.Cu``, and from
then on both see it. solar_charger's J1/J2 USB-C peg holes are the measured case:
the committed fill crosses all four, and the board's first refill-and-save leaves it
that way, so the SECOND refill carved 0.24-3.38 mm² off four inner pours.
:mod:`kicad_mcp.npth_layers` hands kicad-cli the ``*.Cu`` form for DRC, refill and
the plot-time refill.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import warnings
from pathlib import Path

import pytest

from kicad_mcp import npth_layers

SOLAR = Path(__file__).resolve().parent.parent.parent / "solar_charger"
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

#: solar_charger's four NPTH peg holes (J1 x2, J2 x2), written ``F&B.Cu`` before SR-2851.
SOLAR_NPTH = {"a956706b-e62d-4bb2-a234-cd245dd536ce", "9e029cdf-ce7d-4237-b9a6-32843839f4c8",
              "5a954dcc-8e4b-4a1d-b840-2a3f57bac777", "e1f2177c-9e1d-4ed1-91bc-36407248af1f"}

_PADS = '''
\t\t(pad "" np_thru_hole circle
\t\t\t(at 1 2)
\t\t\t(size 0.65 0.65)
\t\t\t(drill 0.65)
\t\t\t(layers "F&B.Cu" "*.Mask")
\t\t\t(uuid "np-legacy")
\t\t)
\t\t(pad "" np_thru_hole circle
\t\t\t(at 3 2)
\t\t\t(drill 0.65)
\t\t\t(layers "*.Cu" "*.Mask")
\t\t\t(uuid "np-new")
\t\t)
\t\t(pad "1" thru_hole rect
\t\t\t(at 0 0)
\t\t\t(drill 0.5)
\t\t\t(layers "F&B.Cu" "*.Mask")
\t\t\t(uuid "pth-legacy")
\t\t)
\t\t(pad "" np_thru_hole oval (at 5 5) (drill 1) (layers F&B.Cu *.Mask) (tstamp np-bare))
'''


#: The pre-SR-2851 fills of the four inner pours the refill carved, as line edits of the
#: committed ``filled_polygon`` sections (SR-2851 upgraded the testbed itself).
LEGACY_FILLS = Path(__file__).resolve().parent / "datasets/npth_legacy_2851/legacy_fills.json"


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _legacy_section(sec: str, rec: dict) -> str:
    assert _sha(sec) == rec["new_sha256"], (
        "solar_charger's fill moved since SR-2851: regenerate datasets/npth_legacy_2851")
    lines = sec.splitlines(keepends=True)
    for i1, i2, repl in reversed(rec["edits"]):
        lines[i1:i2] = repl
    out = "".join(lines)
    assert _sha(out) == rec["legacy_sha256"]
    return out


def legacy_solar_text() -> str:
    """solar_charger as it was before SR-2851: the four peg holes written ``F&B.Cu`` and
    the In1/In2 fill KiCad 10 poured across them while reading that token."""
    from kicad_mcp.zone_fill_transplant import _fill_section, _parse

    text = (SOLAR / "solar_charger.kicad_pcb").read_text()
    doc = json.loads(LEGACY_FILLS.read_text())
    zones = _parse(text)["zones"]
    for z, rec in doc["zones"].items():
        sec = _fill_section(zones[z]["block"])
        assert text.count(sec) == 1
        text = text.replace(sec, _legacy_section(sec, rec), 1)
    for uuid in SOLAR_NPTH:
        tail = f'(layers "*.Cu" "*.Mask")\n\t\t\t(uuid "{uuid}")'
        assert text.count(tail) == 1, uuid
        text = text.replace(tail, tail.replace('"*.Cu"', '"F&B.Cu"'), 1)
    return text


def _copy_solar(tmp_path: Path) -> Path:
    """A copy of the legacy (pre-SR-2851) solar_charger, with its project file."""
    shutil.copyfile(SOLAR / "solar_charger.kicad_pro", tmp_path / "solar_charger.kicad_pro")
    pcb = tmp_path / "solar_charger.kicad_pcb"
    pcb.write_text(legacy_solar_text())
    return pcb


def test_only_legacy_npth_pads_are_rewritten():
    out, uuids = npth_layers.normalize_text(_PADS)
    assert uuids == ["np-legacy", "np-bare"]
    # the plated pad keeps its token: KiCad reads both tokens alike there (SR-1756)
    assert out.count('"F&B.Cu"') == 1 and '(uuid "pth-legacy")' in out
    assert out.count('(layers "*.Cu"') == 3
    assert "(layers F&B.Cu" not in out
    assert npth_layers.normalize_text(out) == (out, [])


def test_hidden_violations_are_new_and_name_a_legacy_pad():
    old = {"items": [{"uuid": "np-legacy"}, {"uuid": "z1"}], "type": "hole_clearance"}
    new = {"items": [{"uuid": "np-legacy"}, {"uuid": "z2"}], "type": "hole_clearance"}
    other = {"items": [{"uuid": "r1"}, {"uuid": "z2"}], "type": "clearance"}
    got = npth_layers.hidden_violations({"violations": [old]}, {"violations": [old, new, other]},
                                        ["np-legacy"])
    assert got == [new]


def test_the_legacy_fixture_carries_the_legacy_pads():
    """The seam tests below are only meaningful on the legacy form. Since SR-2851 the
    testbed itself is upgraded, so they run on the rebuilt pre-SR-2851 board."""
    assert npth_layers.legacy_npth_pads(SOLAR / "solar_charger.kicad_pcb") == []
    assert set(npth_layers.normalize_text(legacy_solar_text())[1]) == SOLAR_NPTH


@needs_cli
def test_the_committed_testbed_fill_clears_the_peg_holes(tmp_path: Path):
    """SR-2851: the committed fill stands clear of J1/J2's four peg holes, so a DRC of
    the testbed reports no hole_clearance there (before SR-2851: 10 errors, 0.000 mm)."""
    from kicad_mcp.drc import run_drc

    for name in ("solar_charger.kicad_pcb", "solar_charger.kicad_pro"):
        shutil.copyfile(SOLAR / name, tmp_path / name)
    res = run_drc(tmp_path / "solar_charger.kicad_pcb", schematic_parity=False)
    hit = [v for v in res.report["violations"] if v["type"] == "hole_clearance"]
    assert hit == [], hit
    assert res.legacy_npth is None


@needs_cli
def test_drc_sees_the_pours_through_the_npth_holes(tmp_path: Path):
    """On main this DRC was clean: the committed fill crosses the holes unseen."""
    from kicad_mcp.drc import run_drc

    pcb = _copy_solar(tmp_path)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = run_drc(pcb, schematic_parity=False)
    hits = [v for v in res.report["violations"] if v["type"] == "hole_clearance"
            and any(i.get("uuid") in SOLAR_NPTH for i in v["items"])]
    assert {i["uuid"] for v in hits for i in v["items"]} >= SOLAR_NPTH, hits
    assert res.legacy_npth["checked"] and res.legacy_npth["hidden_violations"] == len(hits)
    assert "legacy_npth" in res.to_dict()
    assert set(npth_layers.legacy_npth_pads(pcb)) == SOLAR_NPTH  # board untouched


@needs_cli
def test_the_first_refill_is_the_fixed_point(tmp_path: Path):
    """On main the first refill kept the pours across the holes and the second one
    carved -3.38 mm² off GND In1.Cu (and three more inner pours)."""
    from kicad_mcp.drc import run_drc, run_refill_zones

    pcb = _copy_solar(tmp_path)
    rules = SOLAR / "solar_charger.kicad_pcb"
    first = run_refill_zones(pcb, rules_from=rules)
    assert first.ok, first.stderr[-500:]
    assert first.legacy_npth["normalized"] and set(first.legacy_npth["pads"]) == SOLAR_NPTH
    drc = run_drc(pcb, schematic_parity=False)
    assert not [v for v in drc.report["violations"] if v["type"] == "hole_clearance"]
    second = run_refill_zones(pcb, rules_from=rules)
    assert second.ok and second.legacy_npth is None
    assert second.zone_fills["changed"] == [], second.zone_fills["changed"]


def test_plot_time_refill_plots_the_normalised_copy(tmp_path: Path, monkeypatch):
    from kicad_mcp.cli import CliResult, KiCadCli

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(f"(kicad_pcb\n\t(version 20241229)\n\t(footprint \"x\"{_PADS}\t)\n)\n")
    seen: list[str] = []

    def fake_run(self, *args):
        seen.append(Path(args[3]).read_text())
        return CliResult(returncode=0, stdout="", stderr="", command=list(args))

    monkeypatch.setattr(KiCadCli, "_run", fake_run)
    cli = KiCadCli(binary="kicad-cli")
    res = cli.export_gerbers(pcb, tmp_path / "g")
    assert seen and npth_layers.normalize_text(seen[0])[1] == []
    assert res.legacy_npth == {"pads": ["np-legacy", "np-bare"], "normalized": True}
    assert npth_layers.legacy_npth_pads(pcb) == ["np-legacy", "np-bare"]  # board untouched
    seen.clear()
    cli.export_gerbers(pcb, tmp_path / "g2", check_zones=False)  # stored fill: as released
    assert npth_layers.normalize_text(seen[0])[1] == ["np-legacy", "np-bare"]
