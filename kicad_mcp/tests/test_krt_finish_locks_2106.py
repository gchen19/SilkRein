"""SR-2106 — the KRT finish locks the board's existing copper so KRT can only
add, and the board it handed back kept those locks: an adopted cooperative
finish shipped 393-538 router-locked items per rp2040 board, which the edge
nudge then refused to move and a second ``autoroute`` treated as fixed.

``KiCadRoutingToolsBackend.route_pcb(locked_nets=...)`` now takes off the
locks it put on, and only those: copper the caller had locked stays locked.
The two places that lock KRT's copper for Freerouting (``krt_then_fr`` and
``cooperative_route``'s bulk stage) release theirs the same way.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from conftest import require_krt

from kicad_mcp.autorouter.residual_route import (
    lock_for_router,
    lock_routed_copper,
    locked_copper_uuids,
    unlock_copper,
)

_BOARD = """(kicad_pcb
\t(version 20241229)
\t(net 0 "")
\t(net 1 "A")
\t(net 2 "B")
\t(footprint "R" (at 1 1)
\t\t(fp_line (start 0 0) (end 1 0) (layer "F.SilkS") (uuid "fp-1"))
\t)
\t(segment
\t\t(start 0 0)
\t\t(end 1 0)
\t\t(width 0.2)
\t\t(layer "F.Cu")
\t\t(net 1)
\t\t(uuid "seg-free")
\t)
\t(segment
\t\t(start 0 1)
\t\t(end 1 1)
\t\t(width 0.2)
\t\t(locked yes)
\t\t(layer "F.Cu")
\t\t(net 1)
\t\t(uuid "seg-user")
\t)
\t(via
\t\t(at 2 2)
\t\t(size 0.6)
\t\t(drill 0.3)
\t\t(layers "F.Cu" "B.Cu")
\t\t(net 2)
\t\t(uuid "via-free")
\t)
\t(segment
\t\t(start 5 5)
\t\t(end 6 5)
\t\t(width 0.2)
\t\t(layer "B.Cu")
\t\t(net 2)
\t\t(uuid "seg-b")
\t)
)
"""


def test_locked_copper_uuids_reads_top_level_copper_only():
    assert locked_copper_uuids(_BOARD) == {"seg-user"}


def test_unlock_copper_undoes_exactly_the_locks_it_is_named(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_BOARD)
    lock_routed_copper(pcb, exclude_nets=["B"])
    assert locked_copper_uuids(pcb.read_text()) == {"seg-free", "seg-user"}
    assert unlock_copper(pcb, {"seg-free", "via-free", "nope"}) == 1
    # the caller's own lock stands; the board is otherwise byte for byte the input
    assert pcb.read_text() == _BOARD


def test_unlock_copper_with_nothing_named_leaves_the_file_alone(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_BOARD)
    assert unlock_copper(pcb, ()) == 0
    assert unlock_copper(pcb, {"seg-user-typo"}) == 0
    assert pcb.read_text() == _BOARD


def test_lock_for_router_returns_only_the_locks_it_added(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_BOARD)
    assert lock_for_router(pcb, exclude_nets=["B"]) == {"seg-free"}   # B is routed: left free
    assert locked_copper_uuids(pcb.read_text()) == {"seg-free", "seg-user"}


def _blocks(text: str) -> dict[str, str]:
    from kicad_mcp.autorouter.finish_adoption import _copper_spans
    out = {}
    for a, b in _copper_spans(text):
        m = re.search(r'\(uuid\s+"([^"]+)"\)', text[a:b])
        out[m.group(1)] = text[a:b]
    return out


def test_krt_finish_ships_the_inputs_lock_state(tmp_path):
    """Live, on a toy: route one net, lock one of its tracks as the user would,
    then let KRT finish the rest with everything locked (the cooperative
    finish's call). The finished board: the user's track still locked, every
    other pre-existing track and every track KRT added unlocked."""
    require_krt()
    from kicad_mcp.authoring.pcb import toys
    from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend

    b = toys.build_toy("decap_ladder", tmp_path / "toy")
    krt = KiCadRoutingToolsBackend()
    first = tmp_path / "first.kicad_pcb"
    r1 = krt.route_pcb(Path(b.pcb), first, nets=["VIN"], timeout_s=300)
    assert r1.ok, r1.reason
    pre = _blocks(first.read_text())
    assert pre, "the first route laid no copper to lock"
    user = min(pre)
    text = first.read_text()
    a = text.index(pre[user])
    blk = pre[user].replace("\t\t(layer", "\t\t(locked yes)\n\t\t(layer", 1)
    first.write_text(text[:a] + blk + text[a + len(pre[user]):])
    assert locked_copper_uuids(first.read_text()) == {user}

    fin = tmp_path / "fin.kicad_pcb"
    r2 = krt.route_pcb(first, fin, nets=["VOUT", "EN", "GND"],
                       locked_nets=["VOUT", "EN", "GND"], timeout_s=300)
    assert r2.ok, r2.reason
    post = _blocks(fin.read_text())
    assert set(pre) <= set(post), "KRT moved copper it was told to keep"
    assert len(post) > len(pre), "KRT added nothing — the test proves nothing"
    assert locked_copper_uuids(fin.read_text()) == {user}
    assert r2.stats["router_locks_released"] == len(pre) - 1


def test_krt_then_fr_ships_krts_copper_unlocked(tmp_path, monkeypatch):
    """``krt_then_fr`` locks KRT's board so Freerouting routes around it, and
    KiCad's SES import keeps locked copper with its uuid — so the locks used to
    ship. Freerouting stubbed: it hands back the locked board plus one track of
    its own, as the import would."""
    from kicad_mcp.autorouter import engines

    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)")

    def fake_krt(pcb_in, *, out_pcb, **kw):
        Path(out_pcb).parent.mkdir(parents=True, exist_ok=True)
        Path(out_pcb).write_text(_BOARD)
        return {"ok": True, "pcb_out": str(out_pcb), "unconnected_after": 1,
                "drc_errors_by_type": {}, "drc_after": {"unconnected_items": [{}]}}

    def fake_fr(pcb_in, out, timeout_s):
        text = Path(pcb_in).read_text()
        assert locked_copper_uuids(text) == {"seg-free", "seg-user", "via-free", "seg-b"}
        own = ('\t(segment\n\t\t(start 9 9)\n\t\t(end 9 8)\n\t\t(width 0.2)\n'
               '\t\t(layer "F.Cu")\n\t\t(net 2)\n\t\t(uuid "fr-own")\n\t)\n')
        Path(out).write_text(text[:text.rstrip().rfind(")")] + own + ")\n")
        return {"ok": True, "pcb_out": str(out)}

    monkeypatch.setattr(engines, "route_krt", fake_krt)
    monkeypatch.setattr(engines, "KiCadCli", object)
    out = tmp_path / "o" / "board.routed.kicad_pcb"
    res = engines.route_with_engine(pcb, "krt_then_fr", out_pcb=out, fr_route=fake_fr,
                                    fr_version="2.4.1", verify=False)
    assert res["stage"] == "fr_finished_around_locked_krt", res.get("reason")
    assert locked_copper_uuids(out.read_text()) == {"seg-user"}     # the user's lock only
    assert res["krt_locked"] == {"locked": 3, "released": 3}
