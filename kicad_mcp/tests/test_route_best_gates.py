"""SR-613 — the gallery harness's fanout search and KRT cooperative finish are
INDEPENDENT gates.

``_route_best``'s old early return sat before both the via-in-pad fanout loop
and the cooperative block, so ``FANOUT=0`` silently disabled the cooperative
finish too — SR-118's "FR+KRT" baseline was in fact FR-alone. These tests pin the
split with stubbed routers (no Freerouting needed):

* default (``try_coop=None``) follows ``try_fanout`` — byte-identical to the
  historical coupling, so every recorded FANOUT=0 baseline keeps its meaning;
* ``try_fanout=False, try_coop=True`` = FR + cooperative and NOTHING else (the
  manufacturable arm — no fanout microvia best-of);
* ``try_fanout=True, try_coop=False`` = fanout search without the finish;
* a clean FR route (0 unrouted) short-circuits everything, as before.

The ``COOP`` env knob mapping in ``fr_residual_count.py`` is pinned too.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import render_nogold_wiring as rw  # noqa: E402


class _Calls:
    def __init__(self):
        self.autoroute = 0
        self.coop = 0
        self.fanout = 0


def _stub_route_best(monkeypatch, tmp_path, calls, *, fr_unrouted=3):
    """Stub every router/oracle ``_route_best`` touches; return common args."""
    placed = tmp_path / "b.kicad_pcb"
    placed.write_text("(kicad_pcb)")
    coop_out = tmp_path / "coop_out.kicad_pcb"
    coop_out.write_text("(kicad_pcb)")

    def fake_autoroute(pcb, backend=None, out_pcb=None, **kw):
        calls.autoroute += 1
        return {"drc_before": {"unconnected_items": [{}] * 5},
                "drc_after": {"unconnected_items": [{}] * fr_unrouted}}

    def fake_coop(pcb, out_pcb=None, **kw):
        calls.coop += 1
        return {"ok": True, "pcb_out": str(coop_out)}

    def fake_vip(bound, circuit, cand, cli=None, nets=None):
        calls.fanout += 1
        return [], 0.3, 0.15                       # no vias -> loop continues

    monkeypatch.setattr(rw, "autoroute", fake_autoroute)
    monkeypatch.setattr(rw, "cooperative_route", fake_coop)
    monkeypatch.setattr(rw, "generate_via_in_pad_fanout", fake_vip)
    monkeypatch.setattr(rw, "_count_unrouted", lambda pcb, cli: 1)
    monkeypatch.setattr(rw, "KiCadCli", object)
    monkeypatch.setattr(rw, "parse_spec", lambda spec, strict=True: object())
    monkeypatch.setattr(rw, "library_recipe", lambda stem: object())
    monkeypatch.setattr(rw, "bind_recipe", lambda circ, rec: [object()])
    monkeypatch.setattr(rw, "_poured_nets", lambda pcb: {"GND"})
    return placed


def test_default_coop_follows_fanout_off(monkeypatch, tmp_path):
    """Legacy arm: try_fanout=False + try_coop=None (the FANOUT=0 default) is
    FR-ALONE — no fanout, no cooperative — exactly the recorded-baseline
    behaviour."""
    calls = _Calls()
    placed = _stub_route_best(monkeypatch, tmp_path, calls)
    out = rw._route_best(placed, {}, "s", None, tmp_path, "b",
                         try_fanout=False, krt_backend=object())
    assert (calls.autoroute, calls.fanout, calls.coop) == (1, 0, 0)
    assert out[3] == "baseline" and out[2] == 3


def test_coop_true_without_fanout_runs_fr_plus_coop_only(monkeypatch, tmp_path):
    """SR-613 acceptance: COOP=1 FANOUT=0 = FR + cooperative and nothing else."""
    calls = _Calls()
    placed = _stub_route_best(monkeypatch, tmp_path, calls)
    out = rw._route_best(placed, {}, "s", None, tmp_path, "b",
                         try_fanout=False, krt_backend=object(), try_coop=True)
    assert (calls.autoroute, calls.fanout, calls.coop) == (1, 0, 1)
    assert out[3] == "cooperative" and out[2] == 1     # 1 < 3 -> adopted


def test_coop_false_with_fanout_skips_finish(monkeypatch, tmp_path):
    """COOP=0 FANOUT=1: the fanout search runs, the finish does not."""
    calls = _Calls()
    placed = _stub_route_best(monkeypatch, tmp_path, calls)
    out = rw._route_best(placed, {}, "s", None, tmp_path, "b",
                         try_fanout=True, krt_backend=object(), try_coop=False)
    assert calls.fanout == 2                     # plane + full arms attempted
    assert calls.coop == 0
    assert out[3] == "baseline"                  # stub emitted no vias


def test_default_coop_follows_fanout_on(monkeypatch, tmp_path):
    """Legacy full flow: try_fanout=True + try_coop=None runs both blocks."""
    calls = _Calls()
    placed = _stub_route_best(monkeypatch, tmp_path, calls)
    rw._route_best(placed, {}, "s", None, tmp_path, "b",
                   try_fanout=True, krt_backend=object())
    assert calls.fanout == 2 and calls.coop == 1


def test_clean_fr_route_short_circuits_everything(monkeypatch, tmp_path):
    """0 unrouted after plain FR: neither search runs, whatever the gates say."""
    calls = _Calls()
    placed = _stub_route_best(monkeypatch, tmp_path, calls, fr_unrouted=0)
    out = rw._route_best(placed, {}, "s", None, tmp_path, "b",
                         try_fanout=True, krt_backend=object(), try_coop=True)
    assert (calls.autoroute, calls.fanout, calls.coop) == (1, 0, 0)
    assert out[2] == 0


def test_fr_residual_count_coop_env_mapping(monkeypatch):
    """COOP env: unset -> None (follow FANOUT), '0' -> False, else True."""
    import importlib

    import fr_residual_count as frc

    for env, want in ((None, None), ("0", False), ("1", True), ("yes", True)):
        if env is None:
            monkeypatch.delenv("COOP", raising=False)
        else:
            monkeypatch.setenv("COOP", env)
        mod = importlib.reload(frc)
        if want is None:
            assert mod.COOP is None, (env, mod.COOP)
        else:
            assert want == mod.COOP, (env, mod.COOP)
    monkeypatch.delenv("COOP", raising=False)
    importlib.reload(frc)
