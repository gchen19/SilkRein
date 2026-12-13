"""Issue SR-91 — scaffolds for the next two openEMS field validations.

Fast analytic self-checks (default suite, no solver) for two ready-to-run study
fixtures, following the ac_pdn plane-pair pattern (deterministic emitter +
closed-form anchor now; the FDTD leg is a skipped ``@openems`` skeleton run on a
quiet box):

* **Edge via-fence cavity** (``make_via_fence.py``) — a grounded plate pair with
  a λ/10 perimeter GND via ring; the study grades the fenced FDTD modes against
  the open-edge baseline.
* **Return-path slot** (``make_return_path.py``) — an F.Cu microstrip crossing a
  slot in its B.Cu reference plane (+ a solid-plane control); the study grades
  the slotted ``|S21|``/``Z_in`` discontinuity against the control.

A bindings-gated (not solver) ``export_to_csxcad`` smoke proves each fixture
actually meshes. See ``design/openems_ac_pdn_cavity_session_plan_2026-07-13.md``.
"""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

from kicad_mcp.analysis.impedance import microstrip_z0, parse_stackup
from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
EX = REPO / "kicad_mcp" / "examples" / "phase_7c_openems"

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings

_VIA_RE = re.compile(
    r'\(via \(at ([\d.]+) ([\d.]+)\) \(size ([\d.]+)\) \(drill ([\d.]+)\) '
    r'\(layers "([^"]+)" "([^"]+)"\) \(net (\d+)\)')
_SEG_RE = re.compile(
    r'\(segment \(start ([\d.]+) ([\d.]+)\) \(end ([\d.]+) ([\d.]+)\) '
    r'\(width ([\d.]+)\) \(layer "([^"]+)"\) \(net (\d+)\)')


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, EX / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ===========================================================================
# Edge via-fence cavity
# ===========================================================================

@pytest.fixture(scope="module")
def vf():
    return _load("make_via_fence")


@pytest.fixture(scope="module")
def vf_expected():
    return json.loads((EX / "expected_via_fence.json").read_text())


def test_via_fence_emitter_deterministic(vf):
    """Committed board is byte-for-byte what the emitter produces now."""
    vias = vf._fence_via_xy(vf.LX_MM, vf.LY_MM, vf.FENCE_PITCH_MM, vf.FENCE_INSET_MM)
    regenerated = vf._emit_pcb(board_l=vf.LX_MM, board_w=vf.LY_MM, vias=vias)
    assert regenerated == (EX / "via_fence.kicad_pcb").read_text()


def test_via_fence_expected_matches_emitter(vf, vf_expected):
    vias = vf._fence_via_xy(vf.LX_MM, vf.LY_MM, vf.FENCE_PITCH_MM, vf.FENCE_INSET_MM)
    assert vf_expected["fence"]["via_count"] == len(vias)
    modes = vf.cavity_modes(vf.LX_MM, vf.LY_MM, vf.EPS_R, max_order=2)
    got = vf_expected["baseline_open_cavity"]["cavity_modes"]
    assert [(m["m"], m["n"]) for m in got] == [(m["m"], m["n"]) for m in modes]
    assert [m["f_hz"] for m in got] == pytest.approx([m["f_hz"] for m in modes])


def test_via_fence_baseline_matches_plane_pair(vf):
    """The via-fence baseline modes stay in lockstep with the bare-plane-pair
    closed form (both are the open-edge f_mn — one source of truth)."""
    pp = _load("make_plane_pair")
    a = vf.cavity_modes(vf.LX_MM, vf.LY_MM, vf.EPS_R, max_order=2)
    b = pp.cavity_modes(vf.LX_MM, vf.LY_MM, vf.EPS_R, max_order=2)
    assert [(m["m"], m["n"]) for m in a] == [(m["m"], m["n"]) for m in b]
    assert [m["f_hz"] for m in a] == pytest.approx([m["f_hz"] for m in b])


def test_via_fence_pitch_under_lambda_tenth(vf_expected):
    """The ring only behaves as a wall if pitch ≤ λ_g/10 at f_ref."""
    assert vf_expected["fence"]["pitch_over_lambda"] <= 0.1


def test_via_fence_vias_roundtrip(vf, vf_expected):
    """Every emitted via is a GND (net 2) F.Cu↔B.Cu through-via inside the inset
    band, and there are exactly as many as the JSON claims."""
    text = (EX / "via_fence.kicad_pcb").read_text()
    vias = _VIA_RE.findall(text)
    assert len(vias) == vf_expected["fence"]["via_count"]
    inset, lx, ly = vf.FENCE_INSET_MM, vf.LX_MM, vf.LY_MM
    for x, y, size, drill, l0, l1, net in vias:
        assert net == "2"
        assert {l0, l1} == {"F.Cu", "B.Cu"}
        assert float(size) == vf.VIA_SIZE_MM and float(drill) == vf.VIA_DRILL_MM
        fx, fy = float(x), float(y)
        on_x_edge = abs(fx - inset) < 1e-6 or abs(fx - (lx - inset)) < 1e-6
        on_y_edge = abs(fy - inset) < 1e-6 or abs(fy - (ly - inset)) < 1e-6
        assert on_x_edge or on_y_edge          # sits on the perimeter ring
        assert inset - 1e-6 <= fx <= lx - inset + 1e-6
        assert inset - 1e-6 <= fy <= ly - inset + 1e-6


def test_via_fence_stackup_resolves():
    su = parse_stackup(EX / "via_fence.kicad_pcb")
    assert [l.kind for l in su] == ["copper", "dielectric", "copper"]
    assert su[1].thickness_mm == pytest.approx(0.20)
    assert su[1].eps_r == pytest.approx(4.4)


@requires_openems
def test_via_fence_meshes():
    """Bindings-gated (not solver): the fixture exports to CSXCAD without error
    and carries both copper layers — it is genuinely meshable."""
    from kicad_mcp.openems.export import export_to_csxcad
    model = export_to_csxcad(EX / "via_fence.kicad_pcb")
    assert set(model.layer_z_mm) >= {"F.Cu", "B.Cu"}


# The @openems via-fence study gate lives in tests/test_openems_via_fence.py.


# ===========================================================================
# Return-path slot
# ===========================================================================

@pytest.fixture(scope="module")
def rp():
    return _load("make_return_path")


@pytest.fixture(scope="module")
def rp_expected():
    return json.loads((EX / "expected_return_path.json").read_text())


def test_return_path_emitters_deterministic(rp):
    for variant in ("solid", "slot", "bridged"):
        assert rp._emit_pcb(variant=variant) == \
            (EX / f"return_path_{variant}.kicad_pcb").read_text()


def test_return_path_expected_matches_emitter(rp, rp_expected):
    z0 = microstrip_z0(rp.TRACE_W_MM, rp.DIELECTRIC_MM, rp.COPPER_MM, rp.EPS_R)
    assert rp_expected["known_answer"]["baseline_z0_ohm"] == pytest.approx(round(z0, 3))


def test_return_path_baseline_z0_sane(rp_expected):
    """The trace is a ~50 Ω-class microstrip over 0.2 mm FR4."""
    assert 40.0 < rp_expected["known_answer"]["baseline_z0_ohm"] < 70.0


def test_return_path_slot_geometry(rp, rp_expected):
    """The slot board splits the reference plane into two B.Cu GND zones with a
    gap of exactly SLOT_W_MM at SLOT_X_MM; the solid control has one zone; the
    trace crosses the slot at mid-span."""
    slot = (EX / "return_path_slot.kicad_pcb").read_text()
    solid = (EX / "return_path_solid.kicad_pcb").read_text()
    gnd_zone = '(net 2) (net_name "GND") (layer "B.Cu")'
    # left + right blocks + two y-margin connectors (finite slot, plane stays
    # connected); the control is one solid pour.
    assert slot.count(gnd_zone) == 4
    assert solid.count(gnd_zone) == 1

    # Trace: full-length F.Cu segment on net SIG (net 1), crossing the slot x.
    seg = _SEG_RE.search(slot)
    assert seg is not None
    x0, y0, x1, y1, w, layer, net = seg.groups()
    assert layer == "F.Cu" and net == "1"
    assert float(w) == pytest.approx(rp.TRACE_W_MM)
    assert float(x0) < rp.SLOT_X_MM < float(x1)     # trace spans the slot

    # Slot geometry recorded in the JSON matches the emitter constants.
    assert rp_expected["slot"]["width_mm"] == pytest.approx(rp.SLOT_W_MM)
    assert rp_expected["slot"]["at_x_mm"] == pytest.approx(rp.SLOT_X_MM)


def test_return_path_bridge_geometry(rp, rp_expected):
    """The bridged board adds an F.Cu GND jumper across the slot + two GND stitch
    vias (net 2, F.Cu↔B.Cu) straddling the gap; solid/slot have no vias."""
    solid = (EX / "return_path_solid.kicad_pcb").read_text()
    slot = (EX / "return_path_slot.kicad_pcb").read_text()
    bridged = (EX / "return_path_bridged.kicad_pcb").read_text()
    assert solid.count("(via ") == 0 and slot.count("(via ") == 0
    vias = _VIA_RE.findall(bridged)
    assert len(vias) == 2
    xs = []
    for x, y, size, drill, l0, l1, net in vias:
        assert net == "2" and {l0, l1} == {"F.Cu", "B.Cu"}
        assert float(y) == pytest.approx(rp.BRIDGE_Y_MM)
        xs.append(float(x))
    # one via each side of the slot ⇒ the jumper actually bridges the gap
    assert min(xs) < rp.SLOT_X_MM < max(xs)
    assert bridged.count('(net_name "GND") (layer "F.Cu")') == 1   # the jumper patch


def test_return_path_stackup_resolves():
    for v in ("solid", "slot", "bridged"):
        su = parse_stackup(EX / f"return_path_{v}.kicad_pcb")
        assert [l.kind for l in su] == ["copper", "dielectric", "copper"]


@requires_openems
def test_return_path_meshes():
    """Bindings-gated (not solver): all three boards export to CSXCAD and carry
    the signal + reference layers."""
    from kicad_mcp.openems.export import export_to_csxcad
    for v in ("solid", "slot", "bridged"):
        model = export_to_csxcad(EX / f"return_path_{v}.kicad_pcb")
        assert set(model.layer_z_mm) >= {"F.Cu", "B.Cu"}
