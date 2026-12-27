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


def _net_of(text: str, block: str) -> str | None:
    """The net name of one copper block, in any of its forms: KiCad-10
    ``(net "GND")``, ``(net 3 "GND")`` or id-only ``(net 3)`` read through the
    board's net table."""
    m = re.search(r'\(net\s+(?:(\d+)\s*)?(?:"([^"]*)")?\)', block)
    if m is None:
        return None
    if m.group(2) is not None:
        return m.group(2)
    table = dict(re.findall(r'^\t\(net\s+(\d+)\s+"([^"]*)"\)', text, re.MULTILINE))
    return table.get(m.group(1))


def test_krt_finish_ships_the_inputs_lock_state(tmp_path):
    """Live, on a toy: route two nets, lock one of the tracks as the user would,
    then let KRT finish the rest with everything locked (the cooperative
    finish's call). The finished board: the user's track still locked, every
    other pre-existing track and every track KRT added unlocked.

    The toy is emitted with GND pours and a GND stitch-via grid (board_emit's
    ``generate_stitching``), so the board the finish starts from carries GND
    vias as well as the first route (#346). GND is one of the finish's nets, so
    ``lock_for_router(exclude_nets=nets)`` leaves those vias free: the router
    locks, and must release, exactly the pre-existing copper on the OTHER nets
    that the user had not locked.

    Two nets, because KRT 0.25 routes VIN in a single straight track where 0.22
    laid three (#908): with VIN alone the user's lock took the only piece and
    left the router none to lock."""
    require_krt()
    from kicad_mcp.authoring.pcb import toys
    from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend

    b = toys.build_toy("decap_ladder", tmp_path / "toy")
    krt = KiCadRoutingToolsBackend()
    first = tmp_path / "first.kicad_pcb"
    r1 = krt.route_pcb(Path(b.pcb), first, nets=["VIN", "EN"], timeout_s=300)
    assert r1.ok, r1.reason
    text = first.read_text()
    pre = _blocks(text)
    net = {u: _net_of(text, blk) for u, blk in pre.items()}
    vin = sorted(u for u in pre if net[u] == "VIN")
    assert vin, "the first route laid no VIN copper to lock"
    assert "EN" in net.values(), "the first route laid no EN copper for the router to lock"
    user = vin[0]                    # the user's lock sits on copper the router would lock
    a = text.index(pre[user])
    blk = pre[user].replace("\t\t(layer", "\t\t(locked yes)\n\t\t(layer", 1)
    first.write_text(text[:a] + blk + text[a + len(pre[user]):])
    assert locked_copper_uuids(first.read_text()) == {user}

    finish_nets = ["VOUT", "GND"]
    router_locked = {u for u in pre if net[u] not in finish_nets} - {user}
    left_free = {u for u in pre if net[u] in finish_nets}
    assert router_locked, "no pre-existing copper for the router to lock — the test proves nothing"
    fin = tmp_path / "fin.kicad_pcb"
    r2 = krt.route_pcb(first, fin, nets=finish_nets,
                       locked_nets=finish_nets, timeout_s=300)
    assert r2.ok, r2.reason
    post = _blocks(fin.read_text())
    assert set(pre) <= set(post), "KRT moved copper it was told to keep"
    assert len(post) > len(pre), "KRT added nothing — the test proves nothing"
    assert locked_copper_uuids(fin.read_text()) == {user}
    assert r2.stats["router_locks_released"] == len(router_locked)
    # the finish's own nets' copper (the toy's GND stitch vias) was never locked
    assert not any("(locked yes)" in post[u] for u in left_free)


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
