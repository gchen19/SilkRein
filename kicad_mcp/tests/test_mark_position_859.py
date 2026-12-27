"""#859 (BF-07): an orientation mark at the wrong end of the part is a finding.

The audit only asked whether a half turn changes the silkscreen, so a TSSOP-20 with its
pin 1 triangle at pin 11, and an LED with its cathode bar at the anode, both counted as
marked. The margins were set on KiCad 10.0.9's whole library (12,139 footprints of ICs,
diodes, LEDs, polarised capacitors, connectors and modules): none is called wrong as
drawn, and with the silk turned by 180 degrees none is called right.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from silkrein.core import sexpr
from silkrein.layout.authoring.pcb import orientation_audit as audit
from silkrein.layout.authoring.pcb import orientation_position as where
from silkrein.parts.authoring import library_footprint as lf
from silkrein.server import design_review as dr

REPO = Path(__file__).resolve().parents[2]
SEEDS = REPO / "evals/fixtures/planted_defects"
MCU = SEEDS / "mcu_blink_swd/project/mcu_blink.kicad_pcb"
BOARDS = [*sorted(SEEDS.glob("*/project/*.kicad_pcb")),
          REPO / "solar_charger/solar_charger.kicad_pcb"]


def _turn_silk(text: str, ref: str, *, y: bool = True) -> str:
    """The board with the silk graphics of ``ref`` turned by 180 degrees (``y=False``:
    mirrored left to right)."""
    for fp in re.findall(r"(?ms)^\t\(footprint .*?^\t\)\n", text):
        if f'"Reference" "{ref}"' not in fp:
            continue

        def point(m: re.Match) -> str:
            return f"({m[1]} {-float(m[2]):g} {-float(m[3]) if y else float(m[3]):g})"

        def graphic(m: re.Match) -> str:
            if "SilkS" not in m[0]:
                return m[0]
            return re.sub(r"\((start|end|mid|xy|center) (\S+) ([^)]+)\)", point, m[0])

        turned = re.sub(r"(?ms)^\t\t\(fp_\w+.*?^\t\t\)\n", graphic, fp)
        assert turned != fp
        return text.replace(fp, turned)
    return pytest.fail(f"no {ref}")


def _board(tmp_path: Path, ref: str, **kw) -> Path:
    out = tmp_path / "b.kicad_pcb"
    out.write_text(_turn_silk(MCU.read_text(), ref, **kw))
    return out


def _of(got: dict, ref: str) -> dict:
    return next((f for f in got["findings"] if f["ref"] == ref), {})


def test_a_pin_1_mark_at_the_far_corner_is_a_finding(tmp_path):
    pcb = _board(tmp_path, "U1")
    got = _of(audit.audit_orientation_marks(pcb).to_dict(), "U1")
    assert got["status"] == "mark_at_wrong_end"
    assert "nearest pad 11, 9.04 mm from pin 1" in got["detail"]
    assert "FOOTPRINT" in got["detail"]
    row = dr._marks(dr.Review(sch=None, pcb=pcb))
    assert row["status"] == "findings"
    assert {"ref": "U1", "status": "mark_at_wrong_end"} in row["worst"]


def test_a_cathode_bar_at_the_anode_is_a_finding(tmp_path):
    pcb = _board(tmp_path, "D1", y=False)
    got = _of(audit.audit_orientation_marks(pcb).to_dict(), "D1")
    assert got["status"] == "mark_at_wrong_end"
    assert "nearest pad 2" in got["detail"]
    assert "taken as the cathode" in got["detail"]      # the board does not name the pin


def test_the_cathode_is_the_pad_the_board_names(tmp_path):
    """An LED whose footprint numbers the anode 1: the pin function decides, so the same
    turned silk is right."""
    pcb = _board(tmp_path, "D1", y=False)
    text = pcb.read_text()
    fp = next(f for f in re.findall(r"(?ms)^\t\(footprint .*?^\t\)\n", text)
              if '"Reference" "D1"' in f)
    named = fp
    for net, function in (("GND", "A"), ("LED_A", "K")):
        named = named.replace(f'(net "{net}")', f'(net "{net}")\n\t\t\t(pinfunction "{function}")')
    assert named.count("pinfunction") == 2
    pcb.write_text(text.replace(fp, named))
    assert _of(audit.audit_orientation_marks(pcb).to_dict(), "D1").get(
        "status") != "mark_at_wrong_end"


@pytest.mark.parametrize("pcb", BOARDS, ids=lambda p: p.stem)
def test_no_real_board_has_a_mark_at_the_wrong_end(pcb):
    got = audit.audit_orientation_marks(pcb).to_dict()
    assert "mark_at_wrong_end" not in got["by_status"]
    listed = {**got["mark_position_unclear"], **got["mark_position_not_judged"]}
    assert set(listed) <= set(got["checked"])       # and what was not judged is named
    assert all(listed.values())


def test_a_position_that_was_not_judged_is_not_a_pass():
    """Two through-hole diodes of the 555 board: the row counts them."""
    pcb = SEEDS / "ne555_pwm_tht/project/ne555_pwm.kicad_pcb"
    row = dr._marks(dr.Review(sch=None, pcb=pcb))
    assert row["status"] == "partly_assessed"
    assert row["unassessed"] == 2


# --- KiCad's own footprints ----------------------------------------------------------

def _place(name: str, *, turned: bool = False, **kw) -> where.MarkPosition:
    path, _ = lf.resolve_library_footprint_path(name)
    if path is None:
        pytest.skip(f"{name} not in the local KiCad library")
    return _judge(path, name, turned=turned, **kw)


def _judge(path: Path, name: str, *, turned: bool = False, **kw) -> where.MarkPosition:
    (part,) = audit._read_parts(sexpr, [None, [*sexpr.loads(path.read_text())]])
    silk = part["silk_segs"]
    if turned:
        xs = [p.x for p in part["pads_local"] if p.number]
        ys = [p.y for p in part["pads_local"] if p.number]
        x, y = min(xs) + max(xs), min(ys) + max(ys)
        silk = [((x - a[0], y - a[1]), (x - b[0], y - b[1])) for a, b in silk]
    return where.mark_position(silk, part["pads_local"], footprint=name,
                               courtyard=part["courtyard_local"], **kw)


@pytest.mark.parametrize(("name", "ref"), [
    ("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "U1"),
    ("Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm", "U1"),
    ("Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm", "U1"),
    ("Package_QFP:LQFP-48_7x7mm_P0.5mm", "U1"),
    ("Package_DIP:DIP-8_W7.62mm", "U1"),
    ("Connector_PinHeader_2.54mm:PinHeader_1x06_P2.54mm_Vertical", "J1"),
    ("LED_SMD:LED_0805_2012Metric", "D1"),
    ("Diode_SMD:D_SOD-123", "D1"),
])
def test_a_stock_footprint_is_right_as_drawn_and_wrong_when_turned(name, ref):
    assert _place(name, ref=ref).verdict == where.OK
    assert _place(name, ref=ref, turned=True).verdict == where.WRONG_END


@pytest.mark.parametrize(("name", "ref", "verdict"), [
    ("Package_TO_SOT_SMD:SOT-23", "Q1", where.ONE_WAY),
    ("Diode_THT:D_DO-41_SOD81_P2.54mm_Vertical_CathodeUp", "D1", where.NOT_JUDGED),
    ("LED_SMD:LED_WS2812B_PLCC4_5.0x5.0mm_P3.2mm", "D1", where.NOT_JUDGED),
    ("Capacitor_SMD:CP_Elec_5x5.3", "C1", where.REPORTED),
])
def test_what_is_not_judged_says_so(name, ref, verdict):
    for turned in (False, True):
        got = _place(name, ref=ref, turned=turned)
        assert (got.verdict, bool(got.why)) == (verdict, True)


def test_a_corner_left_open_at_pin_1_does_not_convict():
    """Three corner brackets and an open corner at pin 1: the bracket with no
    counterpart is at the far corner, and the footprint is right."""
    pads = [where.LocalPad(str(i + 1), x, y, smd=True) for i, (x, y) in enumerate(
        [(-2, -1), (-2, 1), (-1, 2), (1, 2), (2, 1), (2, -1), (1, -2), (-1, -2)])]
    silk = [seg for sx, sy in ((1, 1), (1, -1), (-1, 1)) for seg in (
        ((sx * 2.6, sy * 2.6), (sx * 2.1, sy * 2.6)), ((sx * 2.6, sy * 2.6), (sx * 2.6, sy * 2.1)))]
    assert where.mark_position(silk, pads, ref="U1").verdict == where.UNCLEAR


@pytest.mark.parametrize(("library", "ref"), [
    ("Package_SO", "U1"), ("Package_TO_SOT_SMD", "U1"), ("Package_QFP", "U1"),
    ("Package_SON", "U1"), ("Diode_SMD", "D1"), ("LED_SMD", "D1")])
def test_no_stock_footprint_is_called_wrong(library, ref):
    probe, _ = lf.resolve_library_footprint_path("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
    if probe is None:
        pytest.skip("no KiCad library")
    files = sorted((probe.parent.parent / f"{library}.pretty").glob("*.kicad_mod"))
    assert files
    wrong = [f.stem for f in files
             if _judge(f, f"{library}:{f.stem}", ref=ref).verdict == where.WRONG_END]
    assert wrong == []
