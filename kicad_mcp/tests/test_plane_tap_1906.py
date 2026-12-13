"""SR-1906 — a plane layer stays reachable for its own net.

SR-1824 kept Freerouting's signal tracks off a poured inner layer by retyping
it ``(type power)`` in the DSN. Freerouting 2.2.4 discards a found connection
whose start or target layer is not active (``AutorouteEngine.
autoroute_connection``), and a power layer is never active — so the pad →
plane tap, which *ends* on the plane's layer, was thrown away. The genuine
tps61235 board went 1 → 3 unconnected: U1.1 alone, and U1.5 + C5.2 + R1.2
joined to each other on F.Cu and to nothing else, with no GND via laid.

The restriction is now a per-class ``(circuit (use_layer …))``: no class may
draw on a plane layer, except a plane's own net on its own layer.

Route-free: the DSN text ``restrict_dsn_plane_layers`` writes, and the DSN
``orchestrator.autoroute`` hands the backend (the export runs for real).
The routed proof is ``test_strategic_copper_generalizes`` (``@freerouting``).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from test_plane_layers_1824 import (
    PLANES,
    CapturingBackend,
    _class_layers,
    _four_layer,
)

from kicad_mcp.autorouter import dsn as dsn_mod
from kicad_mcp.autorouter import orchestrator
from kicad_mcp.autorouter import plane_layers as pl


@pytest.fixture
def no_ses_import(monkeypatch):
    monkeypatch.setattr(dsn_mod, "import_ses", lambda pcb_in, ses, pcb_out=None: {"ok": True})


DSN = """(pcb x
  (structure
    (layer F.Cu
      (type signal)
    )
    (layer In1.Cu
      (type %(in1)s)
    )
    (layer In2.Cu
      (type signal)
    )
    (layer B.Cu
      (type signal)
    )
    (plane GND (polygon In1.Cu 0  0 0  1 0  1 1  0 0))
    (plane "+3V3" (polygon In2.Cu 0  0 0  1 0  1 1  0 0))
    (plane GND (polygon B.Cu 0  0 0  1 0  1 1  0 0))
  )
  (network
    (class kicad_default "" A GND "Net-(U1-PG)"
      B
      (circuit
        (use_via v)
      )
      (rule
        (width 200)
        (clearance 155)
      )
    )
    (class "Pwr,Default" "+3V3"
      (circuit
        (use_via v)
      )
      (rule
        (width 400)
      )
    )
    (class z_RF RF
  (circuit (use_via v))
  (rule (width 900) (clearance 155))
)
    (class bare C
      (rule
        (width 200)
      )
    )
    (class_class (classes kicad_default z_RF)
      (rule (clearance 300))
    )
  )
)
"""


def _restrict(tmp_path, layers, in1="signal"):
    p = tmp_path / "b.dsn"
    p.write_text(DSN % {"in1": in1})
    return pl.restrict_dsn_plane_layers(p, layers), p.read_text()


def _class_nets(text: str) -> dict[str, list[str]]:
    out = {}
    for block in pl._blocks(text, "class"):
        head = re.match(r"\(class((?:\s+" + pl._DSN_NAME + r")+)", block)
        toks = re.findall(pl._DSN_NAME, head.group(1))
        out[toks[0].strip('"')] = [t.strip('"') for t in toks[1:]]
    return out


def test_no_class_may_draw_on_a_plane_layer_but_the_planes_own_net(tmp_path):
    rep, text = _restrict(tmp_path, ["In1.Cu", "In2.Cu"])
    layers = _class_layers(text)
    assert layers["kicad_default"] == ["F.Cu", "B.Cu"]
    assert layers["z_RF"] == ["F.Cu", "B.Cu"]              # the augment's one-line circuit
    assert layers["bare"] == ["F.Cu", "B.Cu"]              # a class with no circuit scope
    assert layers["Pwr,Default"] == ["F.Cu", "In2.Cu", "B.Cu"]      # +3V3 keeps In2 only
    assert layers["kicad_default__plane_In1"] == ["F.Cu", "In1.Cu", "B.Cu"]
    assert rep["classes"] == layers
    assert rep["plane_nets"] == {"In1.Cu": ["GND"], "In2.Cu": ["+3V3"]}


def test_the_layer_itself_stays_signal(tmp_path):
    """The regression: ``(type power)`` is what made the plane unreachable."""
    _, text = _restrict(tmp_path, ["In1.Cu", "In2.Cu"])
    assert "(type power)" not in text and "use_net" not in text
    assert text.count("(type signal)") == 4


def test_a_layer_the_dsn_carries_as_power_is_retyped_signal(tmp_path):
    rep, text = _restrict(tmp_path, ["In1.Cu", "In2.Cu"], in1="power")
    assert rep["retyped"] == ["In1.Cu"]
    assert "(type power)" not in text
    assert _class_layers(text)["kicad_default"] == ["F.Cu", "B.Cu"]


def test_a_plane_net_sharing_a_class_with_signals_is_moved_to_a_copy(tmp_path):
    rep, text = _restrict(tmp_path, ["In1.Cu", "In2.Cu"])
    nets = _class_nets(text)
    assert nets["kicad_default"] == ["", "A", "Net-(U1-PG)", "B"]   # quoting kept, GND gone
    assert nets["kicad_default__plane_In1"] == ["GND"]
    assert nets["Pwr,Default"] == ["+3V3"]                          # alone: no copy
    assert rep["split"] == ["kicad_default"]
    assert '"Net-(U1-PG)"' in text and '(class "Pwr,Default" "+3V3"' in text
    copy = next(b for b in pl._blocks(text, "class") if "kicad_default__plane_In1" in b)
    assert "(use_via v)" in copy and "(width 200)" in copy and "(clearance 155)" in copy
    # every net is still in exactly one class
    flat = [n for ns in nets.values() for n in ns]
    assert sorted(flat) == sorted(["", "A", "GND", "Net-(U1-PG)", "B", "+3V3", "RF", "C"])
    assert text.count("(class_class") == 1


def test_only_the_named_layers_are_restricted(tmp_path):
    rep, text = _restrict(tmp_path, ["In1.Cu"])
    layers = _class_layers(text)
    assert layers["kicad_default"] == ["F.Cu", "In2.Cu", "B.Cu"]
    assert layers["Pwr,Default"] == ["F.Cu", "In2.Cu", "B.Cu"]
    assert layers["kicad_default__plane_In1"] is None        # GND may use every layer
    assert rep["classes"]["kicad_default__plane_In1"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]


def test_the_result_still_parses_as_balanced_scopes(tmp_path):
    _, text = _restrict(tmp_path, ["In1.Cu", "In2.Cu"])
    depth = 0
    for ch in re.sub(r'"[^"]*"', '""', text):
        depth += {"(": 1, ")": -1}.get(ch, 0)
        assert depth >= 0
    assert depth == 0


def test_restricting_twice_changes_nothing_more(tmp_path):
    p = tmp_path / "b.dsn"
    p.write_text(DSN % {"in1": "signal"})
    pl.restrict_dsn_plane_layers(p, ["In1.Cu", "In2.Cu"])
    once = p.read_text()
    assert pl.restrict_dsn_plane_layers(p, ["In1.Cu", "In2.Cu"])["changed"] is False
    assert p.read_text() == once


def test_a_class_the_augment_adds_is_restricted_too(tmp_path, no_ses_import):
    """The restriction runs LAST: an impedance class written by the DSN augment
    must not be the one class left free to cross the planes."""
    board = _four_layer(tmp_path / "b.kicad_pcb", zones=PLANES)
    backend = CapturingBackend()
    r = orchestrator.autoroute(board, backend, verify=False,
                               si_impedance_widths=[{"net": "VOUT", "width_mm": 0.9}])
    assert r["ok"] is True
    layers = _class_layers(backend.dsns[0])
    assert layers["z_VOUT"] == ["F.Cu", "B.Cu"]
    assert all(v is not None for v in layers.values()), layers


def test_the_plane_net_keeps_its_own_layer_in_the_dsn_freerouting_gets(
        tmp_path, no_ses_import):
    board = _four_layer(tmp_path / "b.kicad_pcb", zones=PLANES)
    backend = CapturingBackend()
    orchestrator.autoroute(board, backend, verify=False)
    dsn = backend.dsns[0]
    nets, layers = _class_nets(dsn), _class_layers(dsn)
    gnd = next(c for c, ns in nets.items() if "GND" in ns)
    vin = next(c for c, ns in nets.items() if "VIN" in ns)
    assert "In1.Cu" in layers[gnd] and "In2.Cu" not in layers[gnd]
    assert "In2.Cu" in layers[vin] and "In1.Cu" not in layers[vin]
    assert "(type power)" not in dsn
