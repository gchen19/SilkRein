"""Phase 6b integration tests — autorouter helpers + end-to-end exit criterion.

Phase 6b sits on top of 6a's scaffolding. The tests here cover:

1. **Helpers without Freerouting running:** list_unrouted_nets groups DRC's
   unconnected_items by net name; strip_tracks_and_vias offline-edits a
   ``.kicad_pcb`` to remove every segment/arc/via.
2. **End-to-end exit criterion:** strip solar_charger, autoroute it, assert
   the router resolves every previously-unconnected net (unconnected →
   zero). Skipped automatically if Java 25 isn't available.

Heavy test (the end-to-end one) takes ~25s on solar_charger and is the
most honest validation of the Phase 6b deliverable. The helper tests are
fast and don't need Java.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.autorouter import (
    FreeroutingJarBackend, autoroute, list_unrouted_nets, strip_tracks_and_vias,
)


# --- paths ------------------------------------------------------------------

SOLAR_CHARGER_DIR = Path(__file__).resolve().parents[2] / "solar_charger"
SOLAR_CHARGER_PCB = SOLAR_CHARGER_DIR / "solar_charger.kicad_pcb"
SOLAR_CHARGER_PRO = SOLAR_CHARGER_DIR / "solar_charger.kicad_pro"


def _require_solar_charger() -> None:
    if not SOLAR_CHARGER_PCB.is_file():
        pytest.skip(f"solar_charger not present at {SOLAR_CHARGER_PCB}")


def _require_freerouting() -> None:
    ok, reason = FreeroutingJarBackend().available()
    if not ok:
        pytest.skip(f"Freerouting unavailable: {reason}")


# --- list_unrouted_nets -----------------------------------------------------


def test_list_unrouted_finds_voltage_divider_vout(tmp_path: Path):
    """The Phase 4b divider emitter produces a single unconnected VOUT net."""
    build_project(
        {"parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603"},
            {"ref": "R2", "value": "10k", "footprint": "0603"},
        ], "nets": [
            {"name": "VIN",  "nodes": [["R1", "1"]]},
            {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"]]},
            {"name": "GND",  "nodes": [["R2", "2"]]},
        ]},
        tmp_path, project_name="d",
        sheet_layout="search",       # #366: the board of a rule-drawn sheet has KiCad's name
    )
    summary = list_unrouted_nets(tmp_path / "d.kicad_pcb")
    assert summary["ok"]
    assert summary["net_count"] == 1
    assert summary["nets"][0]["name"] == "VOUT"
    assert summary["nets"][0]["pad_count"] == 2


def test_list_unrouted_extracts_net_name_from_bracketed_description():
    """Confirms the [NET] regex handles KiCad's actual description format."""
    from kicad_mcp.autorouter.tools import _extract_net_name
    assert _extract_net_name("Pad 1 [VOUT] of R2 on F.Cu") == "VOUT"
    assert _extract_net_name("Pad A12 [+3V0_Display] of U1 on B.Cu") == "+3V0_Display"
    assert _extract_net_name("no brackets here") is None
    assert _extract_net_name("") is None


def test_list_unrouted_on_fully_routed_board_returns_empty():
    """solar_charger is fully routed — no unconnected groups expected."""
    _require_solar_charger()
    summary = list_unrouted_nets(SOLAR_CHARGER_PCB)
    assert summary["ok"]
    assert summary["net_count"] == 0
    assert summary["group_count"] == 0


# --- strip_tracks_and_vias --------------------------------------------------


def test_strip_removes_all_segments_and_vias(tmp_path: Path):
    """solar_charger: 1181 segments + 266 vias known from Phase 1 testing."""
    _require_solar_charger()
    out = tmp_path / "stripped.kicad_pcb"
    result = strip_tracks_and_vias(SOLAR_CHARGER_PCB, out)
    assert result["ok"]
    # Exact counts may drift if solar_charger is re-routed by hand; require
    # non-trivial removal rather than a hard number.
    assert result["removed"]["segment"] > 100
    assert result["removed"]["via"] > 50
    assert result["total_removed"] > 150
    # Output file should be smaller (tracks are the bulk of a routed PCB).
    assert result["output_bytes"] < result["input_bytes"]


def test_strip_output_is_drc_runnable(tmp_path: Path):
    """Stripped PCB must remain a valid .kicad_pcb — DRC should run on it."""
    _require_solar_charger()
    out = tmp_path / "stripped.kicad_pcb"
    strip_tracks_and_vias(SOLAR_CHARGER_PCB, out)
    shutil.copy(SOLAR_CHARGER_PRO, out.with_suffix(".kicad_pro"))
    # After stripping, many nets become unrouted.
    summary = list_unrouted_nets(out)
    assert summary["ok"]
    assert summary["net_count"] > 10, (
        f"stripped board should have many unrouted nets; got {summary['net_count']}"
    )


def test_strip_preserves_footprints(tmp_path: Path):
    """Strip drops tracks/vias but must leave every footprint intact."""
    _require_solar_charger()
    out = tmp_path / "stripped.kicad_pcb"
    strip_tracks_and_vias(SOLAR_CHARGER_PCB, out)
    src_text = SOLAR_CHARGER_PCB.read_text()
    stripped_text = out.read_text()
    src_fp_count = src_text.count("\n\t(footprint ")
    stripped_fp_count = stripped_text.count("\n\t(footprint ")
    assert src_fp_count == stripped_fp_count, (
        f"footprint count changed: {src_fp_count} → {stripped_fp_count}"
    )
    assert src_fp_count > 100   # solar_charger has 115 parts


# --- delete_tracks (SR-570) ----------------------------------------------------


def test_delete_tracks_refuses_filterless_call(tmp_path: Path):
    """No filter = strip's job; delete_tracks must refuse, not nuke."""
    _require_solar_charger()
    from kicad_mcp.autorouter import delete_tracks
    result = delete_tracks(SOLAR_CHARGER_PCB, tmp_path / "out.kicad_pcb")
    assert result["ok"] is False
    assert "strip_tracks_and_vias" in result["error"]
    assert not (tmp_path / "out.kicad_pcb").exists()


def test_delete_tracks_per_net_ripup(tmp_path: Path):
    """SR-570: per-net rip-up — remove exactly GND's copper, keep the rest.

    This is the capability whose absence made the SR-531 repair_drc scenario
    unpassable: the only headless repair was strip-everything + full
    re-route, which the rubric's max_nets_ripped exists to forbid.
    """
    _require_solar_charger()
    import re

    from kicad_mcp.autorouter import delete_tracks
    out = tmp_path / "ripped.kicad_pcb"
    src_before = SOLAR_CHARGER_PCB.read_bytes()
    result = delete_tracks(SOLAR_CHARGER_PCB, out, nets=["GND"], verify=False)
    assert result["ok"], result
    assert result["total_removed"] > 0
    assert set(result["removed_by_net"]) == {"GND"}
    assert result["unknown_nets"] == []
    # Input board untouched.
    assert SOLAR_CHARGER_PCB.read_bytes() == src_before
    # Output still carries OTHER nets' copper — targeted, not a strip.
    text = out.read_text()
    assert text.count("\n\t(segment") > 0
    # No remaining segment/via references GND's net id.
    m = re.search(r'\(net (\d+) "GND"\)', text)
    assert m, "GND net declaration must survive (footprint pads carry it)"
    gnd_id = m.group(1)
    for block_head in re.finditer(
            r"\n\t\((?:segment|via|arc)[\s(]", text):
        # find the enclosing block's (net N) — cheap scan forward.
        chunk = text[block_head.start():block_head.start() + 600]
        nm = re.search(r"\(net (\d+)\)", chunk)
        if nm is not None:
            assert nm.group(1) != gnd_id, "a GND item survived the rip-up"


def test_delete_tracks_by_uuid_removes_exactly_one(tmp_path: Path):
    """The precise form: one uuid in, exactly that one item out — with an
    honest drc_delta on the result (verify=True path)."""
    _require_solar_charger()
    import re

    from kicad_mcp.autorouter import delete_tracks
    src = SOLAR_CHARGER_PCB.read_text()
    m = re.search(
        r'\n\t\(segment\n(?:.*\n)*?\t\t\(uuid "([^"]+)"\)', src)
    assert m, "no segment uuid found in solar_charger"
    target = m.group(1)
    out = tmp_path / "one_less.kicad_pcb"
    result = delete_tracks(SOLAR_CHARGER_PCB, out, uuids=[target])
    assert result["ok"], result
    assert result["total_removed"] == 1
    assert result["removed_uuids"] == [target]
    assert target not in out.read_text()
    # verify=True default: DRC delta present (kicad-cli on this box).
    assert "drc_delta" in result or "warnings" in result


def test_delete_tracks_reports_unknown_net(tmp_path: Path):
    """A typo'd net name must be surfaced, not silently match nothing."""
    _require_solar_charger()
    from kicad_mcp.autorouter import delete_tracks
    result = delete_tracks(
        SOLAR_CHARGER_PCB, tmp_path / "o.kicad_pcb",
        nets=["NOT_A_REAL_NET"], verify=False,
    )
    assert result["ok"]
    assert result["total_removed"] == 0
    assert result["unknown_nets"] == ["NOT_A_REAL_NET"]
    assert result["warnings"]


# --- end-to-end exit criterion ----------------------------------------------


@pytest.mark.freerouting
def test_phase_6b_exit_criterion_strip_then_autoroute(tmp_path: Path):
    """Phase 6b exit criterion: stripped solar_charger, autoroute, verify the
    loop runs end-to-end and Freerouting makes real progress.

    Per PHASES.md Phase 6: *"Freerouting is Java-based and occasionally gets
    stuck. Need a hard timeout + ability to accept partial solutions."* The
    test therefore asserts the loop works and routing progressed, not that
    every net reaches zero. solar_charger is a 4-layer, 115-part density
    that Freerouting can't always fully resolve without hand-tuning.

    Steps:
      1. Strip solar_charger's tracks + vias.
      2. list_unrouted_nets → record initial unrouted count (>> 0).
      3. autoroute with a modest pass budget so the test stays under a minute.
      4. Assert: ok=True, SES imported, unrouted_after < unrouted_before
         (monotonic progress).

    Takes ~30s; skipped automatically if Java isn't available.
    """
    _require_solar_charger()
    _require_freerouting()

    stripped = tmp_path / "stripped.kicad_pcb"
    strip_tracks_and_vias(SOLAR_CHARGER_PCB, stripped)
    shutil.copy(SOLAR_CHARGER_PRO, stripped.with_suffix(".kicad_pro"))

    before = list_unrouted_nets(stripped)
    assert before["ok"]
    initial_unrouted = before["net_count"]
    print(f"[phase 6b] initial unrouted nets after strip: {initial_unrouted}")
    assert initial_unrouted > 0, "strip failed to produce any unrouted nets"

    routed = tmp_path / "routed.kicad_pcb"
    # Freerouting on a stripped 4-layer board routes fast (~30s) but the
    # SES writeback can take 1-3 minutes afterward. Budget 10 minutes.
    res = autoroute(
        stripped, FreeroutingJarBackend(),
        options={"passes": 10},
        out_pcb=routed,
        timeout_s=600.0,
        verify=True,
    )
    assert res["ok"], f"autoroute failed: {res}"
    assert routed.exists()

    # Copy pro so the post-autoroute DRC can read rules.
    shutil.copy(SOLAR_CHARGER_PRO, routed.with_suffix(".kicad_pro"))
    after = list_unrouted_nets(routed)
    assert after["ok"]
    delta = initial_unrouted - after["net_count"]
    print(f"[phase 6b] unrouted nets after autoroute: {after['net_count']} "
          f"(delta {delta:+d})")
    # Monotonic progress: Freerouting resolved at least one net. The number
    # of fully-resolved nets varies with pass count + board density; asserting
    # any improvement is the right lower bound for the exit criterion.
    assert after["net_count"] < initial_unrouted, (
        f"autoroute made no progress: {initial_unrouted} → {after['net_count']}"
    )


@pytest.mark.freerouting
def test_autoroute_honors_timeout(tmp_path: Path):
    """Pathological timeout returns a structured failure, not a hung process."""
    _require_solar_charger()
    _require_freerouting()
    # Strip + autoroute with an impossibly-short timeout. 1s can't complete
    # on solar_charger (~25s typical). Expect ok=False with a timeout reason
    # in backend_result.
    stripped = tmp_path / "stripped.kicad_pcb"
    strip_tracks_and_vias(SOLAR_CHARGER_PCB, stripped)
    shutil.copy(SOLAR_CHARGER_PRO, stripped.with_suffix(".kicad_pro"))
    res = autoroute(
        stripped, FreeroutingJarBackend(),
        options={"passes": 1},
        out_pcb=tmp_path / "routed.kicad_pcb",
        timeout_s=1.0,
        verify=False,
    )
    assert not res["ok"]
    br = res.get("backend_result", {})
    assert "timed out" in (br.get("reason") or "").lower() or \
        "timed out" in str(res).lower(), res


# --- adaptive clearance margin (margin_fallback) ----------------------------
# Control-flow tests with a stub backend + stubbed DSN export/import — no KiCad
# or Freerouting needed (fast + deterministic). The real-FR proof is the bq6
# 6-layer route, where the padded DSN hangs FR 2.2.4 and the fallback rescues it.


class _StubBackend:
    """DsnRouterBackend stub: fails the padded DSN, succeeds the margin-0
    fallback (whose name ends ``.m0.dsn``). Records the DSNs it was handed."""

    name = "stub"

    def __init__(self, fail_first: bool = True):
        self.fail_first = fail_first
        self.routed: list[str] = []

    def available(self):
        return True, ""

    def route(self, dsn_path, out_dir, options=None, timeout_s=0.0):
        from kicad_mcp.autorouter.base import AutorouterResult
        dsn_path = Path(dsn_path)
        self.routed.append(dsn_path.name)
        is_fallback = dsn_path.name.endswith(".m0.dsn")
        if self.fail_first and not is_fallback:
            return AutorouterResult(ok=False, backend=self.name, reason="hang")
        ses = Path(out_dir) / (dsn_path.stem + ".ses")
        ses.write_text("(ses)")
        return AutorouterResult(ok=True, backend=self.name, ses_path=ses)


def _stub_dsn(monkeypatch):
    from kicad_mcp.autorouter import orchestrator

    def fake_export(p, out):
        Path(out).write_text("(pcb (clearance 150))")
        return {"ok": True, "size_bytes": 22}

    monkeypatch.setattr(orchestrator._dsn, "export_dsn", fake_export)
    monkeypatch.setattr(orchestrator._dsn, "import_ses", lambda *a, **k: {"ok": True})


def test_margin_fallback_retries_at_zero_on_route_failure(tmp_path, monkeypatch):
    """A padded route that fails to produce an SES retries once at margin 0; the
    routed board comes from the fallback and the result records it."""
    _stub_dsn(monkeypatch)
    pcb = tmp_path / "b.kicad_pcb"; pcb.write_text("(kicad_pcb)")
    backend = _StubBackend(fail_first=True)
    res = autoroute(pcb, backend, out_pcb=tmp_path / "out.kicad_pcb",
                    verify=False, clearance_margin_um=5.0)
    assert res["ok"] is True
    assert res["margin_fallback_used"] is True
    assert res["clearance_margin_um_used"] == 0.0
    # padded DSN tried first, then the margin-0 fallback
    assert len(backend.routed) == 2
    assert backend.routed[0].endswith(".dsn") and not backend.routed[0].endswith(".m0.dsn")
    assert backend.routed[1].endswith(".m0.dsn")


def test_margin_no_fallback_when_first_route_succeeds(tmp_path, monkeypatch):
    """Happy path is unchanged: when the padded route succeeds, the fallback
    never fires and the recorded margin stays the requested value."""
    _stub_dsn(monkeypatch)
    pcb = tmp_path / "b.kicad_pcb"; pcb.write_text("(kicad_pcb)")
    backend = _StubBackend(fail_first=False)
    res = autoroute(pcb, backend, out_pcb=tmp_path / "out.kicad_pcb",
                    verify=False, clearance_margin_um=5.0)
    assert res["ok"] is True
    assert res["margin_fallback_used"] is False
    assert res["clearance_margin_um_used"] == 5.0
    assert len(backend.routed) == 1


def test_margin_fallback_disabled_hard_fails(tmp_path, monkeypatch):
    """With margin_fallback=False, a padded-route failure is returned as-is (no
    retry) — the explicit opt-out."""
    _stub_dsn(monkeypatch)
    pcb = tmp_path / "b.kicad_pcb"; pcb.write_text("(kicad_pcb)")
    backend = _StubBackend(fail_first=True)
    res = autoroute(pcb, backend, out_pcb=tmp_path / "out.kicad_pcb",
                    verify=False, clearance_margin_um=5.0, margin_fallback=False)
    assert res["ok"] is False and res["stage"] == "route"
    assert res["margin_fallback_used"] is False
    assert len(backend.routed) == 1
