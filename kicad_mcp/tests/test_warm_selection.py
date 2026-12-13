"""The parallel warm-up of the selection memos changes nothing but time (SR-3573).

``tests/_warm_selection.py`` builds a fixture's recorded selection candidates in
forked children and hands them to the two memos the search reads, so the
``tps546c25`` auto-select tests fit a hosted job. That is only sound if a warmed
search ships what a cold one does. This file checks it on cheap fixtures whose
searches reach the same machinery the big one does (the open-lanes shift, the
derake levers, the absolute-floor rescue), each in fresh interpreters, because a
memo shared between the two arms would make the comparison vacuous:

* cold, recording what it built; cold again without recording; warm from that
  record — all three must agree on the combo and the canonical sheet, byte for byte;
* the warm arm must actually have been served (a warm-up that silently warmed
  nothing would pass the first check by being a second cold run);
* a STALE record — every candidate but one dropped, and a combo the search never
  asks for added — still gives the same answer.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

KMCP = Path(__file__).resolve().parents[1]

# lm2662: open_lanes in its combo; i2c_pullup_pair: derake levers; mosfet_gate_drive:
# the absolute-floor rescue composes pin_anchor.
FIXTURES = ("lm2662", "i2c_pullup_pair", "mosfet_gate_drive")


def _run(fx: str, mode: str, warm_dir: Path, tmp: Path) -> dict:
    dest = tmp / f"{fx}.{mode}.{len(list(tmp.iterdir()))}.json"
    env = {**os.environ, "SILKROUTE_WARM_DIR": str(warm_dir), "PYTHONPATH": str(KMCP),
           "SILKROUTE_WARM_WORKERS": "2"}
    subprocess.run([sys.executable, "-m", "tests._warm_selection", fx, mode, str(dest)],
                   cwd=KMCP, env=env, check=True, capture_output=True, text=True)
    return json.loads(dest.read_text())


@pytest.mark.slow          # ~4 min a fixture: four fresh interpreters each
@pytest.mark.parametrize("fx", FIXTURES)
def test_a_warmed_search_ships_what_a_cold_one_does(fx, tmp_path):
    warm_dir = tmp_path / "warm"
    rec = _run(fx, "record", warm_dir, tmp_path)
    cold = _run(fx, "cold", warm_dir, tmp_path)
    warm = _run(fx, "warm", warm_dir, tmp_path)
    assert warm["warm"]["record"] and warm["warm"]["served"] > 0, warm["warm"]
    assert warm["warm"]["stale_spec"] is False
    for other in (cold, warm):
        assert other["combo"] == rec["combo"], (other["mode"], other["combo"], rec["combo"])
        assert other["canon"] == rec["canon"], f"{fx}: {other['mode']} sheet differs"

    # A stale record: most of it gone, one combo nobody asks for added.
    path = warm_dir / f"{fx}.json"
    r = json.loads(path.read_text())
    r["candidates"] = [*r["candidates"][:1], {"combo": {"align_decaps": True,
                                                        "port_labels": True,
                                                        "decap_anchor": True}, "s": 0}]
    r["emits"] = r["emits"][-1:]
    r["spec_sha"] = "stale"
    path.write_text(json.dumps(r))
    stale = _run(fx, "warm", warm_dir, tmp_path)
    assert stale["warm"]["stale_spec"] is True
    assert stale["combo"] == rec["combo"]
    assert stale["canon"] == rec["canon"], f"{fx}: a stale record changed the sheet"


def test_the_tps546c25_record_is_committed():
    """The record the three slow tests warm from. Without it they still pass, cold,
    at ~5.6 h hosted each — past the job cap the plan sized them for."""
    from tests import _warm_selection as w
    r = json.loads(w.record_path("tps546c25").read_text())
    assert r["candidates"] and r["emits"]
