"""#86 — a second solver's opinion of an antenna verdict.

The solves are recorded: ``fixtures/openems_86/sweeps.json`` holds EMerge's sweep of the
committed boards and openEMS sweeps of the BLE board, one on a sound rig and the others on
rigs broken on purpose. ``design/antenna_cross_check_86_2026-12-25.md`` says how they were
made. The question that matters is the last group's: does a broken rig read ``agree: false``?
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import numpy as np
import pytest
from silkrein.analysis.traceability.verdicts import pass_refusal
from silkrein.em.openems import antenna_cross_check as cc
from silkrein.em.openems import antenna_estimate as est
from silkrein.em.openems import antenna_gate as gate

FIX = Path(__file__).parent / "fixtures"
SOLVES = Path(__file__).resolve().parents[2] / "design/antenna_reference_solves_641"
SWEEPS = json.loads((FIX / "openems_86/sweeps.json").read_text())
BLE = FIX / "openems_2442/ble_ifa.kicad_pcb"
#: board: (f0, band, bar, its openEMS sweep on record)
BOARDS = {
    "ble": (2.44175e9, [2.4e9, 2.4835e9], -10.0, "openems_2442/ble_ifa.ifa_result.json"),
    "lte_mid": (1.94e9, [1.71e9, 2.17e9], -6.0, "openems_2762/lte_mid_ifa.ifa_result.json"),
    "wifi5": (5.5e9, [5.15e9, 5.85e9], -10.0, ("wifi5.zin.json", "wifi5_base")),
    "lora": (915e6, [902e6, 928e6], -10.0, ("lora.zin.json", "lora_c039")),
    "wifi5_r5": (5.5e9, [5.15e9, 5.85e9], -10.0, "openems_2625/wifi5_r5.ifa_result.json"),
    "lte_mid_r5": (1.94e9, [1.71e9, 2.17e9], -6.0, "openems_2763/lte_mid_r5.ifa_result.json"),
    "lte_low_r6": (829e6, [698e6, 960e6], -6.0, "openems_2763/lte_low_r6.ifa_result.json"),
    "lte_low_r7": (829e6, [698e6, 960e6], -6.0, "openems_2775/lte_low_r7.ifa_result.json"),
    "lora_r7": (915e6, [902e6, 928e6], -10.0, "openems_2775/lora_r7.ifa_result.json"),
}


def _sweep(d: dict) -> tuple:
    return np.asarray(d["freq_hz"], float), np.asarray(d["re"]) + 1j * np.asarray(d["im"])


def _on_record(board: str) -> tuple:
    where = BOARDS[board][3]
    if isinstance(where, tuple):
        return _sweep(json.loads((SOLVES / where[0]).read_text())[where[1]])
    doc = json.loads((FIX / where).read_text())
    t = doc.get("result", doc)["best"]["resonance"]["band_trace"]
    return _sweep({"freq_hz": t["f_hz"], "re": t["re_z_ohm"], "im": t["im_z_ohm"]})


def _judge(sweep: tuple, second: tuple, board: str = "ble", **kw) -> dict:
    f0, band, bar, _ = BOARDS[board]
    return cc.judge(sweep, second, f0_hz=f0, band_hz=band, bar_db=bar,
                    **{"not_comparable": [], "masked": False, **kw})


#: Its edges at -6 dB are 2.5 % apart, past #86's 2 %; every other figure is inside.
EDGE_PAST_LIMIT = "lte_low_r7"


@pytest.mark.parametrize("board", [b for b in BOARDS if b != EDGE_PAST_LIMIT])
def test_emerge_agrees_with_the_sweeps_on_record(board):
    r = _judge(_on_record(board), _sweep(SWEEPS["emerge"][board]), board)
    assert r["agree"] is True, r["why"]
    # a true answer names the figures it says nothing on
    flat = [f"{end} band edge" for end, ok in zip(("lower", "upper"), r["band_edges_sharp"],
                                                  strict=True) if not ok]
    assert r["not_compared"] == [
        *(["delta_f_pct"] if r["delta_f_pct"] is None else []),
        *(["delta_band_pct"] if r["delta_band_pct"] is None else flat)]
    if board == "lte_mid":                          # its lower edges are 3.5 % apart
        assert r["not_compared"] == ["lower band edge"]
    assert r["s11_rms_db"] <= cc.TOLERANCE["s11_rms_db"] == 2.5
    for key in ("delta_f_pct", "delta_band_pct"):
        assert r[key] is None or abs(r[key]) <= 2.0 == cc.TOLERANCE[key]
    assert r["delta_f_pct"] is not None


def test_a_level_a_few_ohms_moved_is_neither_agreement_nor_a_broken_rig():
    """Two sound boards miss a limit by the band's edge alone: the folded LTE one, and a
    board the gate passed (EMerge 31 ohm at f0 against 42). Not a pass, not an alarm."""
    gated = json.loads((FIX / "openems_86/gated_0p8mm.json").read_text())
    for r in (_judge(_on_record(EDGE_PAST_LIMIT), _sweep(SWEEPS["emerge"][EDGE_PAST_LIMIT]),
                     EDGE_PAST_LIMIT),
              _judge(_sweep(gated["gate"]), _sweep(gated["emerge"]))):
        assert r["agree"] is None and abs(r["delta_f_pct"]) < 2.0
        assert 2.0 < abs(r["delta_band_pct"]) < 3.0
        assert "delta_band_pct" in r["why"][0] and "a few ohms" in r["why"][-1]


def test_a_bar_only_one_solver_meets_is_a_level_too():
    """At -15 dB the gated board's gate sweep passes and EMerge's does not, 0.11 apart in
    reflection: the same few ohms, so not a broken rig. A broken one stays false there."""
    gated = json.loads((FIX / "openems_86/gated_0p8mm.json").read_text())
    ask = {"f0_hz": 2.44175e9, "band_hz": [2.4e9, 2.4835e9], "bar_db": -15.0,
           "not_comparable": [], "masked": False}
    r = cc.judge(_sweep(gated["gate"]), _sweep(gated["emerge"]), **ask)
    assert r["agree"] is None and cc.BAR_MISSED in r["why"], r
    r = cc.judge(_sweep(gated["emerge"]), _sweep(gated["gate"]), **ask)     # and the other way
    assert r["agree"] is None and cc.BAR_MET in r["why"], r
    broken = _sweep(SWEEPS["openems_ble"]["feed_stub"])
    assert cc.judge(broken, _sweep(SWEEPS["emerge"]["ble"]), **ask)["agree"] is False


@pytest.mark.parametrize("wide", [0, 1])
def test_a_span_the_sweep_cuts_off_is_not_a_missed_bar(wide):
    """One solver's span runs off the end of its sweep. It meets the bar there, so its
    lost edge is no figure, and nothing says that it missed."""
    f, z = _sweep(json.loads((FIX / "openems_86/gated_0p8mm.json").read_text())["gate"])
    pair = [(f, z), (f, z)]
    near = f <= 2.5e9                                   # inside the gate's own span
    pair[wide] = (f, np.where(near, z, z[near][-1]))
    r = _judge(*pair)
    edges = [r["gate_band_edges_hz"], r["band_edges_hz"]]
    assert edges[wide] is None and edges[1 - wide]
    assert not r["bar_met_by_gate_only"] and not r["bar_met_by_second_only"]
    assert not [w for w in r["why"] if w in (cc.BAR_MISSED, cc.BAR_MET)], r["why"]
    assert r["not_compared"] == ["delta_band_pct"]


@pytest.mark.parametrize("side", [0, 1])
def test_a_sweep_with_a_nan_is_no_comparison(side):
    pair = [_on_record("ble"), _sweep(SWEEPS["emerge"]["ble"])]
    f, z = pair[side]
    pair[side] = (f, np.where(np.arange(len(z)) == 1, np.nan, z))
    r = _judge(*pair)
    assert r["agree"] is None and "not numbers" in r["why"][0]


def test_a_moved_resonance_is_never_called_a_few_ohms():
    f, z = _on_record("ble")
    r = _judge((0.975 * f, z), (f, z))
    assert r["agree"] is False and r["gamma_rms"] < cc.GAMMA_RMS, r


def test_a_badly_matched_port_is_judged_by_its_phase():
    """|S11| hides 2 nH in series with a 4 ohm port; the complex reflection does not."""
    f, z = _on_record("lora")
    r = _judge((f, z + 2j * np.pi * f * 2e-9), _sweep(SWEEPS["emerge"]["lora"]), "lora")
    assert r["agree"] is False and len(r["why"]) == 1 and r["why"][0].startswith("gamma_rms")


def test_the_sound_rig_of_the_broken_set_agrees():
    r = _judge(_sweep(SWEEPS["openems_ble"]["control"]), _sweep(SWEEPS["emerge"]["ble"]))
    assert r["agree"] is True, r["why"]


@pytest.mark.parametrize("rig", [k for k, v in SWEEPS["openems_ble"].items()
                                 if v["broken"] and k != "mur"])
def test_a_broken_rig_reads_agree_false(rig):
    r = _judge(_sweep(SWEEPS["openems_ble"][rig]), _sweep(SWEEPS["emerge"]["ble"]))
    assert r["agree"] is False and r["why"], r


def test_two_of_the_broken_rigs_pass_the_gates_own_run_checks():
    """What the second solver is for: these runs are healthy, on the wrong model."""
    for rig in ("feed_stub", "pads_undrawn"):
        assert SWEEPS["openems_ble"][rig]["healthy"] is True


def test_the_other_absorber_at_the_same_air_is_not_seen():
    """#86 names MUR in place of PML as a defect to catch. With the gate's own air it
    moves the sweep by less than the tolerance, so the check cannot see it."""
    r = _judge(_sweep(SWEEPS["openems_ble"]["mur"]), _sweep(SWEEPS["emerge"]["ble"]))
    assert r["agree"] is True and abs(r["delta_band_pct"]) > 1.0


# --- when the comparison says nothing ------------------------------------------------


def test_a_kind_of_board_never_compared_is_null_and_keeps_the_figures():
    broken = _sweep(SWEEPS["openems_ble"]["feed_stub"])
    r = _judge(broken, _sweep(SWEEPS["emerge"]["ble"]), not_comparable=["never compared"])
    assert r["agree"] is None and r["why"][0] == "never compared" and len(r["why"]) > 1
    assert r["s11_rms_db"] > 2.5


def test_a_sweep_that_misses_the_band_is_null():
    f, z = _on_record("ble")
    r = _judge((f, z), (f[f > 2.45e9], z[f > 2.45e9]))
    assert r["agree"] is None and "span the band" in r["why"][0]


def test_a_difference_the_mask_can_make_is_null_and_one_it_cannot_is_false():
    """A coat only lowers the gate's sweep, and only by so much."""
    f, z = _on_record("ble")
    lower, higher, far = ((f * k, z) for k in (0.975, 1.025, 0.95))
    second = (f, z)
    assert _judge(lower, second)["agree"] is False
    coated = _judge(lower, second, masked=True)
    assert coated["agree"] is None and "solder mask" in coated["why"][-1]
    assert _judge(higher, second, masked=True)["agree"] is False
    assert _judge(far, second, masked=True)["agree"] is False


def test_a_mask_shift_that_runs_off_the_band_excuses_nothing():
    """EMerge sweeps to 1.4 f0; moved down 2 % it no longer spans a band that ends just
    below that, and "no figures" was read as "no difference"."""
    f, z = _sweep(SWEEPS["openems_ble"]["feed_stub"])
    ask = {"f0_hz": 2.44175e9, "band_hz": [2.4e9, 1.38 * 2.44175e9], "bar_db": -10.0}
    r = cc.judge((f, z), _sweep(SWEEPS["emerge"]["ble"]), not_comparable=[], masked=True, **ask)
    assert r["compared_hz"] and r["agree"] is False, r


# --- the tool ------------------------------------------------------------------------


@pytest.fixture
def board(tmp_path, monkeypatch):
    """The BLE board with the gate's two sidecars beside it, and EMerge's recorded answer."""
    pcb = tmp_path / BLE.name
    shutil.copy(BLE, pcb)
    f0, band, bar, _ = BOARDS["ble"]
    port = est._request(BLE, "AE1", f0, band, bar, None, 60.0)["port"]

    def record(rig: str = "control", **over) -> Path:
        zf = SWEEPS["openems_ble"][rig]
        gate.write_zin_sidecar(pcb, "AE1", zf, z0=50.0, rig_reasons=[])
        gate.write_verdict_sidecar(pcb, {
            "antenna_ref": "AE1", "pcb_sha256": gate.pcb_sha256(pcb), "passed": True,
            "f0_hz": f0, "band_hz": band, "thresholds": {"s11_max_db": bar}, "port": port,
            **over})
        return pcb

    record.solved = []

    def solve(model, **_kw):
        record.solved.append(model)
        return {"ok": True, **SWEEPS["emerge"]["ble"], "engine_version": "recorded",
                "size": {}, "copper": "perfect conductor", "left_out": None}

    monkeypatch.setattr(est, "emerge_solve", solve)
    return record


def test_a_broken_rig_behind_a_pass_is_named_and_the_verdict_stands(board):
    pcb = board("feed_stub")
    before = {p.name: p.read_bytes() for p in pcb.parent.iterdir()}
    r = cc.antenna_cross_check(str(pcb))
    assert r["ok"] and r["cross_check"]["agree"] is False
    assert r["gate_passed"] is True and r["is_verdict"] is False
    assert {p.name: p.read_bytes() for p in pcb.parent.iterdir()} == before
    assert "use verdict_field cross_check.agree" in pass_refusal("antenna_cross_check", r, "ok")


def test_a_sound_verdict_agrees(board):
    r = cc.antenna_cross_check(str(board()))
    assert r["ok"] and r["cross_check"]["agree"] is True and r["structure_class"] == "trace"


def test_no_sweep_or_a_stale_one_is_refused_before_a_solve(board):
    pcb = board()
    pcb.write_text(pcb.read_text() + "\n")
    r = cc.antenna_cross_check(str(pcb))
    assert r["ok"] is False and "edited after" in r["error"]
    r = cc.antenna_cross_check(str(pcb), antenna_ref="AE2")
    assert r["ok"] is False and "openems_antenna_gate first" in r["error"]
    assert not board.solved


def test_a_routed_board_is_solved_and_not_judged(board, monkeypatch):
    monkeypatch.setattr(est, "_is_routed", lambda _model: True)
    r = cc.antenna_cross_check(str(board("feed_stub")))
    assert r["ok"] and r["cross_check"]["agree"] is None
    assert "trace+routed" in r["cross_check"]["why"][0]


def test_copper_the_second_model_lacks_is_not_a_disagreement(board, monkeypatch):
    monkeypatch.setattr(est, "_left_out_of_antenna", lambda *_a: ["pad AE1.3 is not drawn"])
    r = cc.antenna_cross_check(str(board("feed_stub")))
    assert r["cross_check"]["agree"] is None and "AE1.3" in r["cross_check"]["why"][0]


def test_a_verdict_on_a_fab_laminate_is_checked_on_that_laminate(board):
    from silkrein.em.openems import gate_stackup
    pcb = board()
    laminate = gate_stackup.fab_laminate(pcb, {"fab_profile": "jlcpcb_2layer",
                                               "finished_thickness_mm": 1.6})
    _, stack = gate_stackup.solved_board(pcb, laminate)
    cc.antenna_cross_check(str(pcb))
    r = cc.antenna_cross_check(str(board(stackup=stack)))
    assert r["ok"], r
    own, fab = (m["dielectrics"][0] for m in board.solved)
    core = next(ly for ly in stack["layers"] if "epsilon_r" in ly)
    assert fab["eps_r"] == core["epsilon_r"] != own["eps_r"]


def _four_layers() -> str:
    """The BLE board with its ground on In1.Cu as well, 0.21 mm under the feed."""
    t = BLE.read_text()
    core = ('(layer "dielectric 1" (type "core") (thickness 1.6) (epsilon_r 4.4) '
            '(loss_tangent 0.02))')
    assert core in t
    t = t.replace('(31 "B.Cu" signal)',
                  '(4 "In1.Cu" signal)\n(6 "In2.Cu" signal)\n(31 "B.Cu" signal)')
    copper = '(layer "In{}.Cu" (type "copper") (thickness 0.0152))'
    slab = ('(layer "dielectric {}" (type "core") (thickness {}) '
            '(epsilon_r 4.4) (loss_tangent 0.02))')
    t = t.replace(core, "\n".join([slab.format(1, 0.21), copper.format(1), slab.format(2, 1.065),
                                   copper.format(2), slab.format(3, 0.21)]))
    ground = re.search(r"\t\(zone \(net 2\).*?\n(?=\t\(zone)", t, re.DOTALL).group(0)
    inner = re.sub(r'\(uuid "[^"]*"\)', "", ground.replace("B.Cu", "In1.Cu"))
    return t.replace(ground, ground + inner)


@pytest.fixture
def gated(board, tmp_path, monkeypatch):
    """``gated(**kw)`` -> a 4-layer board behind the gate itself, its solve replaced."""
    from silkrein.em.openems import run
    monkeypatch.setattr(run, "simulate_ports", lambda *_a, **_k: {
        "ok": True, "z_in_freq_ohm": SWEEPS["openems_ble"]["control"], "loss_model": {},
        "engine_health": {"verdict": "decayed", "healthy": True}, "mesh": {}})
    f0, band, bar, _ = BOARDS["ble"]

    def run_gate(**kw) -> Path:
        pcb = tmp_path / "four.kicad_pcb"
        pcb.write_text(_four_layers())
        r = gate.antenna_gate(pcb, antenna_ref="AE1", f0_hz=f0, band_hz=band, s11_max_db=bar,
                              port={"at": [5.7838, 17.0], "width_mm": 2.949273, "axis": "x"}, **kw)
        assert r["verdict_path"], r
        return pcb

    run_gate.solved = board.solved
    return run_gate


def test_the_second_solve_is_fed_between_the_gates_layers(gated):
    """``ref_layer`` is an argument of the gate, not a key of the port. Left out, EMerge
    was fed through the inner ground to the far side of the board."""
    pcb = gated(ref_layer="In1.Cu")
    assert cc.antenna_cross_check(str(pcb))["ok"]
    assert gated.solved[0]["port"]["v_mm"][2] == pytest.approx(0.21, abs=0.05)
    path = gate.verdict_path_for(pcb)              # a verdict from before the layers were kept
    doc = json.loads(path.read_text())
    assert doc["antennas"]["AE1"].pop("ref_layer") == "In1.Cu"
    path.write_text(json.dumps(doc))
    r = cc.antenna_cross_check(str(pcb))
    assert r["cross_check"]["agree"] is None
    assert any("which layers" in w for w in r["cross_check"]["why"])


def test_an_old_record_is_blamed_for_a_port_off_the_copper(gated, monkeypatch):
    monkeypatch.setattr(est, "board_model", lambda *_a, **_k: (_ for _ in ()).throw(
        est.EstimateRefused("port: there is no copper on B.Cu")))
    pcb = gated(ref_layer="In1.Cu")
    assert cc.antenna_cross_check(str(pcb))["error"].startswith("port: ")
    path = gate.verdict_path_for(pcb)
    doc = json.loads(path.read_text())
    del doc["antennas"]["AE1"]["ref_layer"]
    path.write_text(json.dumps(doc))
    assert "openems_antenna_gate again" in cc.antenna_cross_check(str(pcb))["error"]


def test_a_fab_build_named_by_its_entry_is_solved_again_on_that_build(gated):
    """JLCPCB's four 4-layer builds share 1.6 mm, so the thickness does not name one."""
    pcb = gated(ref_layer="In1.Cu",
                stackup={"fab_profile": "jlcpcb_4layer", "entry": "JLC04161H-7628"})
    r = cc.antenna_cross_check(str(pcb))
    assert r["ok"], r


def test_a_void_gate_run_is_neither_confirmed_nor_blamed(board):
    pcb = board(passed=False, reasons=["engine health: the run did not decay"])
    zf = SWEEPS["openems_ble"]["control"]
    gate.write_zin_sidecar(pcb, "AE1", zf, z0=50.0,
                           rig_reasons=["engine health: the run did not decay"])
    r = cc.antenna_cross_check(str(pcb))
    assert r["cross_check"]["agree"] is None and r["gate_rig_reasons"]
    assert "not usable" in r["cross_check"]["why"][0]


def test_without_emerge_the_answer_says_how_to_get_it(board, monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(est, "emerge_status", lambda: {"available": False, "why": "run it"})
    r = cc.antenna_cross_check(str(board()))
    assert r["ok"] is False and r["refused"] == "engine_unavailable"
