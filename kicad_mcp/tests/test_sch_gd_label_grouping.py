"""group_same_net_pin_labels lever — collapse same-net collinear pin-stub labels
to ONE label + connecting wire (attacks label_over_pin_text on connector-as-IC
placeholders). Netlist-preserving + ERC-clean; see
design/sch_gd_detector_gaps_2026-07-05.md (prototype v2)."""
import json
import os
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.glue import _group_same_net_pin_labels
from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, WireSeg
from tests.conftest import seeded_footprints


def _geo(labels):
    g = Geometry()
    g.labels = [LabelGlyph(at=at, net=net) for at, net in labels]
    return g


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    """SR-960: test_lever_reduces_label_over_pin_text_erc_clean_lt3045 below calls
    ``lt3045_build._register()`` directly, which seeds FOOTPRINT_CATALOG with
    no teardown of its own — this module is the mutation site for that key."""
    with seeded_footprints("LT3045_DFN10"):
        yield


# --- unit: the collapse mechanism -------------------------------------------

def test_collapses_collinear_same_net_run():
    # 3 VIN labels stacked vertically 2.54 apart (a connector VINx3 stack)
    g = _geo([((0.0, 0.0), "VIN"), ((0.0, 2.54), "VIN"), ((0.0, 5.08), "VIN")])
    removed = _group_same_net_pin_labels(g)
    assert removed == 2
    assert len([l for l in g.labels if l.net == "VIN"]) == 1     # one survivor
    assert len([w for w in g.wires if w.net == "VIN"]) == 2       # spanning wires


def test_preserves_connectivity_every_pin_reachable():
    # every ORIGINAL label position must remain covered by a kept label or a wire
    # endpoint of its net (no orphaned pin → ERC-safe by construction).
    orig = [((0.0, 0.0), "VIN"), ((0.0, 2.54), "VIN"), ((0.0, 5.08), "VIN")]
    g = _geo(orig)
    _group_same_net_pin_labels(g)
    covered = {l.at for l in g.labels if l.net == "VIN"}
    for w in g.wires:
        if w.net == "VIN":
            covered.add(w.a); covered.add(w.b)
    for at, _ in orig:
        assert at in covered, f"pin {at} orphaned by grouping"


def test_singleton_net_untouched():
    g = _geo([((0.0, 0.0), "SET")])
    assert _group_same_net_pin_labels(g) == 0
    assert len(g.labels) == 1 and not g.wires


def test_noncollinear_same_net_not_grouped():
    # two VOUT labels that share neither x nor y — not a stack, leave both
    g = _geo([((0.0, 0.0), "VOUT"), ((7.62, 3.81), "VOUT")])
    assert _group_same_net_pin_labels(g) == 0
    assert len(g.labels) == 2 and not g.wires


def test_gap_max_blocks_long_spanning_wire():
    # two same-net collinear labels 10 mm apart (> GAP_MAX) must NOT be wired
    # together — a long connecting wire would rake across intervening bodies.
    g = _geo([((0.0, 0.0), "GND"), ((0.0, 10.0), "GND")])
    assert _group_same_net_pin_labels(g) == 0
    assert len(g.labels) == 2 and not g.wires


def test_horizontal_run_also_grouped():
    g = _geo([((0.0, 0.0), "GND"), ((2.54, 0.0), "GND")])
    assert _group_same_net_pin_labels(g) == 1
    assert len([w for w in g.wires if w.net == "GND"]) == 1


# --- integration: the lever on a real connector-as-IC fixture ---------------

def _erc_errors(sch: Path) -> int:
    kc = shutil.which("kicad-cli") or os.path.expanduser("~/.local/bin/kicad-cli")
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "erc.json"
        subprocess.run([kc, "sch", "erc", "--exit-code-violations", "--format",
                        "json", "-o", str(out), str(sch)],
                       capture_output=True, text=True)
        j = json.loads(out.read_text())
        return sum(1 for s in j.get("sheets", []) for v in s.get("violations", [])
                   if v.get("severity") == "error")


@pytest.mark.slow
def test_lever_reduces_label_over_pin_text_erc_clean_lt3045(monkeypatch):
    """On lt3045 (Conn_01x11 placeholder), the lever drops label_over_pin_text and
    stays ERC-clean (netlist whole). Both runs pass the flag so both bypass the
    auto-selector → identical base levers, isolating the grouping effect.

    SR-2247: measured with SR-2209's ship-time struck-label flip held off in both
    arms. The flip alone takes the OFF arm's label_over_pin_text 5 -> 1, which
    left the lever nothing to clear (1 -> 1); that is a different pass's win, and
    this test pins what the LEVER clears (5 -> 3 with the flip off)."""
    from tests import lt3045_build as LB
    import kicad_mcp.authoring.sch_gd.glue as _glue
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    monkeypatch.setattr(_glue, "_ship_label_flip", lambda spec, res, diag=None: res)
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

    LB._register()
    spec = LB._spec()
    out = Path(tempfile.mkdtemp())

    def build(flag):
        res = run_on_spec(spec, group_same_net_pin_labels=flag)
        sch = out / f"lt3045_g{flag}.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, sch)
        kinds = Counter(v["kind"] for v in diagnose(sch, spec)["violations"])
        return sch, kinds

    sch_off, k_off = build(False)
    sch_on, k_on = build(True)

    assert k_on["label_over_pin_text"] < k_off["label_over_pin_text"], (
        f"grouping did not reduce label_over_pin_text: "
        f"{k_off['label_over_pin_text']} -> {k_on['label_over_pin_text']}")
    assert _erc_errors(sch_off) == 0
    assert _erc_errors(sch_on) == 0, "grouping broke the netlist (ERC errors)"
    # grouping must not introduce a new lethal/HARD kind on the connector base
    for lethal in ("wire_over_power_glyph", "wire_through_body"):
        assert k_on[lethal] <= k_off[lethal]
