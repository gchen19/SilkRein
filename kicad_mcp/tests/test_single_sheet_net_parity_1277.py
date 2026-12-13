"""SR-1277 — a single-sheet build named its nets two different ways.

The schematic drew board-level nets as plain ``(label …)``, which KiCad names
with the sheet path — ``/VIN`` — while the PCB writer wrote the bare ``VIN`` on
the pad. Same net, two names, and every one shows up in ``kicad-cli pcb drc
--schematic-parity`` as a ``net_conflict``.

The rule that fixes it already existed: SR-545 promotes sheet-local nets to
``global_label``, which KiCad leaves bare. It was gated on
``len(sheet_names) > 1`` and a single-sheet build does not even route through
``hierarchy.py``, so the common case never got it.

⚠ The promotion is OPT-IN, and the reason is measured. A ``global_label`` is
physically wider than a plain label, but the placer sizes every label with
``_util.plain_label_bbox`` (``arrow_length_mm=0.0``) — so promoted labels are
positioned as if plain and then collide for real. On ``pic_programmer`` the
demo canary measures lex[:3] (0, 9, 38) -> (0, 25, 50). Flipping the default
needs the geometry model to know the label kind first; these tests pin the
capability and the default so that flip is a deliberate, measured act.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.hierarchy import sheet_local_nets_to_promote

REF = Path(__file__).parent / "datasets/hand_authored_references"


def _spec(name: str) -> dict:
    return json.loads((REF / name / "spec.json").read_text())


# --- the rule ---------------------------------------------------------------

def test_the_promotion_rule_is_one_function_not_two_copies():
    """SR-545's rule lived inside `build_multi_sheet_project`. It is now a named
    helper both paths call, which is the whole point: a single-sheet build was
    wrong precisely because the rule was unreachable from it."""
    import inspect

    from kicad_mcp.authoring.sch import hierarchy
    src = inspect.getsource(hierarchy.build_multi_sheet_project)
    assert "sheet_local_nets_to_promote(" in src, (
        "the multi-sheet path must call the shared helper, not re-implement it")


def test_power_nets_are_never_promoted():
    """They emit power symbols and KiCad already treats those as global.
    Promoting would give the same net two naming mechanisms."""
    from kicad_mcp.authoring.pcb_writer import parse_spec

    circuit = parse_spec(_spec("ams1117"), strict=False)
    promoted = set(sheet_local_nets_to_promote(circuit, use_trace_solver=True))
    assert promoted, "expected at least one promotable net on ams1117"
    assert not (promoted & {"GND", "VCC", "+3V3", "+5V"}), (
        f"a power net was promoted: {promoted}")


def test_an_explicit_local_style_is_an_opt_out_not_an_oversight():
    from kicad_mcp.authoring.pcb_writer import parse_spec

    spec = _spec("ams1117")
    target = spec["nets"][0]["name"]
    for n in spec["nets"]:
        if n["name"] == target:
            n["net_style"] = "local"
    circuit = parse_spec(spec, strict=False)
    assert target not in sheet_local_nets_to_promote(
        circuit, use_trace_solver=True)


def test_the_588_one_pin_no_connect_carve_out_holds():
    """A 1-pin auto-named `Net-(…)` is a no-connect. `build_sch` demotes it to
    a `(no_connect …)` marker in the plain-label branch ONLY, so promoting it
    emits a `global_label` on one pin and earns an `isolated_pin_label` ERC
    error. It also cannot buy anything: a no-connect has no net on the board to
    disagree with."""
    from kicad_mcp.authoring.pcb_writer import parse_spec

    # SOT-223 pad 4 (the tab) is undeclared in the ams1117 spec, so a 1-node
    # net on it is a genuine no-connect rather than a double-declared pad.
    spec = _spec("ams1117")
    spec["nets"].append({"name": "Net-(U1-Pad4)", "nodes": [["U1", "4"]]})
    circuit = parse_spec(spec, strict=False)
    assert "Net-(U1-Pad4)" not in sheet_local_nets_to_promote(
        circuit, use_trace_solver=True)
    # …and with the solver OFF the demotion it feeds does not run, so the
    # carve-out does not apply and the net is promotable again. This half is
    # what proves the carve-out is CONDITIONAL rather than a blanket skip of
    # every auto-named net.
    assert "Net-(U1-Pad4)" in sheet_local_nets_to_promote(
        circuit, use_trace_solver=False)


# --- the default ------------------------------------------------------------

def test_promoting_every_label_is_not_the_default():
    """``True`` / ``"all"`` — every label of the net — costs measured legibility (wider
    glyphs), so it stays a deliberate choice. Since SR-1797 the default is ``"one"``: one
    global label per net, which buys the same names (see test_one_global_label_1797)."""
    import inspect

    from kicad_mcp.authoring.project_builder import build_project
    p = inspect.signature(build_project).parameters["single_sheet_global_labels"]
    assert p.default == "one"


@pytest.mark.parametrize("name", ["ams1117"])
def test_opting_in_makes_the_schematic_and_the_pcb_agree(tmp_path, name):
    """The capability, end to end and through the real gate: build, then ask
    `kicad-cli` whether the two files agree about every net name."""
    from kicad_mcp.authoring.project_builder import build_project
    from kicad_mcp.cli import KiCadCli

    spec = _spec(name)
    outs = {}
    for arm, on in (("off", False), ("on", True)):
        d = tmp_path / arm
        d.mkdir()
        res = build_project(spec, str(d), project_name=name, place_board=True,
                            single_sheet_global_labels=on)
        rep = (KiCadCli().drc(Path(res["files"]["pcb"]),
                              report_path=d / "p.json",
                              schematic_parity=True).report or {})
        items = rep.get("schematic_parity") or []
        outs[arm] = sum(
            1 for i in items
            if "doesn't match net given by schematic (/" in (i.get("description") or ""))
    assert outs["off"] > 0, (
        "the defect is expected to reproduce with the flag off — if it does "
        "not, the emitter changed and this test is measuring nothing")
    assert outs["on"] == 0, (
        f"opting in must clear every `/NAME` vs `NAME` conflict, got {outs['on']}")
