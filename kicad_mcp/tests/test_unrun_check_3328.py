"""SR-3328 — a check that is BROKEN must not read like a check that could not run.

Each best-effort check below catches broadly so that a missing kicad-cli or an
unreadable board never sinks its tool. Before SR-3328 the same handler reported a
``TypeError`` inside the check in the same words, so a dead check said "not
checked" forever (SR-3307 was one: gerbonara dividing by zero).

Per converted site: an injected ``TypeError`` must come back with a
machine-readable ``check_error`` (and a warning where the caller has a list),
while the failure the site EXPECTS keeps its plain record. The last test is the
census: a new broad handler that builds such a record by hand fails here.
"""
from __future__ import annotations

import ast
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

import kicad_mcp  # noqa: F401  (puts packages/*/src on sys.path, SR-3087)
from tests.util.product_tree import product_files

REPO = Path(__file__).resolve().parents[2]
KEY = "check_error"


class _Boom(TypeError):
    """The programming error every site is fed."""


def _boom(*_a, **_k):
    msg = "unsupported operand type(s) for +: 'int' and 'str'"
    raise _Boom(msg)


def _raiser(exc: BaseException):
    def raise_it(*_a, **_k):
        raise exc
    return raise_it


def _marked(rec: dict, key: str = "checked") -> dict:
    """Assert ``rec`` is an un-run record carrying the marker; return the marker."""
    assert rec[key] is False
    assert isinstance(rec.get("reason"), str) and rec["reason"]
    err = rec.get(KEY)
    assert isinstance(err, dict), f"no {KEY!r} on {rec}"
    assert err["type"] == "_Boom"
    assert "unsupported operand" in err["message"]
    assert "_boom, test_unrun_check_3328.py:" in err["raised_at"]
    return err


def _plain(rec: dict, key: str = "checked") -> None:
    assert rec[key] is False
    assert rec.get("reason")
    assert KEY not in rec, f"an expected failure was marked as a defect: {rec}"


def _detached():
    from silkroute.core.drc import DetachedBoardError
    return DetachedBoardError("no .kicad_pro beside it")


def _no_cli():
    from silkroute.core.cli import KiCadCliNotFoundError
    return KiCadCliNotFoundError("kicad-cli not found")


# --- the helper --------------------------------------------------------------

def test_unrun_marks_only_the_unexpected(caplog):
    from silkroute.core.unrun_check import check_error_warning, unrun

    with caplog.at_level(logging.WARNING, logger="silkroute.core.unrun_check"):
        quiet = unrun(FileNotFoundError("nope"), expected=(OSError,))
    assert quiet == {"checked": False, "reason": "FileNotFoundError: nope"}
    assert check_error_warning(quiet, "x") is None
    assert not caplog.records

    try:
        _boom()
    except TypeError as exc:
        with caplog.at_level(logging.WARNING, logger="silkroute.core.unrun_check"):
            loud = unrun(exc, expected=(OSError,), what="the thing", key="ran",
                         verdict="unchecked")
    _marked(loud, "ran")
    assert loud["verdict"] == "unchecked"
    assert loud["reason"].startswith("_Boom: unsupported operand")
    msg = check_error_warning(loud, "drc")
    assert msg.startswith("drc: the check itself FAILED with an unexpected _Boom")
    assert "defect in the check" in msg
    assert [r for r in caplog.records if "the thing" in r.getMessage() and r.exc_info]


def test_unrun_keeps_the_reason_a_site_words_itself():
    from silkroute.core.unrun_check import unrun

    rec = unrun(ValueError("x" * 500), reason="could not read L1 — " + "y" * 500, limit=40)
    assert rec["reason"] == ("could not read L1 — " + "y" * 500)[:40]
    assert rec[KEY]["type"] == "ValueError"


# --- core: refill fill delta, fill transplant -----------------------------------

def test_fill_delta_site(monkeypatch, tmp_path):
    from silkroute.core import drc, zone_fill_diff

    _plain(drc._fill_delta({}, tmp_path / "missing.kicad_pcb"))
    _plain(drc._fill_delta(drc._read_fills(tmp_path / "missing.kicad_pcb"), tmp_path / "x"))
    assert drc._fill_delta("legacy reason", tmp_path / "x") == {
        "checked": False, "reason": "legacy reason"}

    monkeypatch.setattr(zone_fill_diff, "compare_zone_fills", _boom)
    _marked(drc._fill_delta({}, tmp_path / "missing.kicad_pcb"))
    monkeypatch.setattr(zone_fill_diff, "read_zone_fills", _boom)
    _marked(drc._fill_delta(drc._read_fills(tmp_path / "b.kicad_pcb"), tmp_path / "b.kicad_pcb"))


def test_fill_transplant_site(monkeypatch, tmp_path):
    from silkroute.core import zone_fill_transplant as zft

    _plain(zft.transplant_unchanged_fills(tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"))
    for name in ("a.kicad_pcb", "b.kicad_pcb"):
        (tmp_path / name).write_text("(kicad_pcb)\n")
    monkeypatch.setattr(zft, "read_zone_fills", _boom)
    _marked(zft.transplant_unchanged_fills(tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"))


# --- the DRC-backed checks -------------------------------------------------------

def test_impedance_coupon_drc_site(monkeypatch, tmp_path):
    from silkroute.core import drc
    from silkroute.fab.authoring import impedance_coupon as ic

    monkeypatch.setattr(drc, "run_drc", _raiser(_detached()))
    _plain(ic._drc(tmp_path / "c.kicad_pcb", None))
    monkeypatch.setattr(drc, "run_drc", _raiser(_no_cli()))
    _plain(ic._drc(tmp_path / "c.kicad_pcb", None))
    monkeypatch.setattr(drc, "run_drc", _boom)
    _marked(ic._drc(tmp_path / "c.kicad_pcb", None))


def test_fab_drc_site(monkeypatch, tmp_path):
    from silkroute.core import drc
    from silkroute.fab import fab_drc

    pcb, report = tmp_path / "b.kicad_pcb", tmp_path / "drc.json"
    monkeypatch.setattr(drc, "run_drc", _raiser(_detached()))
    rec = fab_drc.board_drc_record(None, pcb, None, report)
    _plain(rec)
    assert rec["verdict"] == "unchecked" and rec["parity_checked"] is False
    assert rec["reason"] == "DetachedBoardError: no .kicad_pro beside it"
    assert len(fab_drc.findings(rec)) == 1

    monkeypatch.setattr(drc, "run_drc", _boom)
    rec = fab_drc.board_drc_record(None, pcb, None, report)
    _marked(rec)
    assert rec["verdict"] == "unchecked" and "command" in rec
    msgs = fab_drc.findings(rec)
    assert len(msgs) == 2 and "defect in the check" in msgs[1]


def test_check_placement_drc_site(monkeypatch, tmp_path):
    from silkroute.core import drc
    from silkroute.layout.authoring.pcb import placement_check as pc

    board = SimpleNamespace(path=tmp_path / "b.kicad_pcb")
    monkeypatch.setattr(drc, "run_drc", _raiser(_detached()))
    rec = pc._drc(board, set())
    _plain(rec, "ran")
    assert rec["error"] == "detached_board"
    monkeypatch.setattr(drc, "run_drc", _raiser(_no_cli()))
    _plain(pc._drc(board, set()), "ran")
    monkeypatch.setattr(drc, "run_drc", _boom)
    _marked(pc._drc(board, set()), "ran")


def test_bga_escape_note_site(monkeypatch, tmp_path):
    from silkroute.layout.authoring.pcb import bga_escape, bga_escape_build

    monkeypatch.setattr(bga_escape, "report_bga_escape",
                        _raiser(FileNotFoundError("no board")))
    _plain(bga_escape_build.build_escape_note(tmp_path / "b.kicad_pcb", None))

    monkeypatch.setattr(bga_escape, "report_bga_escape", _boom)
    _marked(bga_escape_build.build_escape_note(tmp_path / "b.kicad_pcb", None))
    result: dict = {}
    bga_escape_build.note_bga_escape(result, tmp_path / "b.kicad_pcb", None)
    _marked(result["bga_escape"])
    assert len(result["warnings"]) == 2
    assert result["warnings"][0].startswith("bga_escape: not checked (")
    assert "defect in the check" in result["warnings"][1]


# --- refills ---------------------------------------------------------------------

def test_antenna_keepout_refill_site(monkeypatch, tmp_path):
    from silkroute.authoring.authoring import antenna_keepout as ak
    from silkroute.core import cli
    from silkroute.route.autorouter import _verify

    monkeypatch.setattr(_verify, "_has_copper_pour", lambda _p: True)
    monkeypatch.setattr(cli, "KiCadCli", _raiser(_no_cli()))
    rec = ak._refill_output(tmp_path / "in.kicad_pcb", tmp_path / "out.kicad_pcb")
    _plain(rec, "refilled")
    assert ak._apply_refill({}, tmp_path / "i", tmp_path / "o", [], refill=False) == []

    monkeypatch.setattr(cli, "KiCadCli", _boom)
    result: dict = {}
    warns = ak._apply_refill(result, tmp_path / "in.kicad_pcb", tmp_path / "out.kicad_pcb",
                             [], refill=True)
    _marked(result["zone_refill"], "refilled")
    assert len(warns) == 1 and "defect in the check" in warns[0]


def test_copper_balance_refill_site(monkeypatch, tmp_path):
    from silkroute.core import drc
    from silkroute.fab import copper_balance as cb

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)\n")
    warns: list[str] = []
    monkeypatch.setattr(drc, "run_refill_zones", _raiser(_detached()))
    copy, rec = cb._refilled_copy(pcb, tmp_path / "w", None, warns)
    assert copy is None and warns == []
    _plain(rec, "refilled")

    monkeypatch.setattr(drc, "run_refill_zones", _boom)
    copy, rec = cb._refilled_copy(pcb, tmp_path / "w", None, warns)
    assert copy is None
    _marked(rec, "refilled")
    assert len(warns) == 1 and warns[0].startswith("zone refill: the check itself FAILED")


def test_copper_balance_cross_check_sites(monkeypatch, tmp_path):
    from silkroute.fab import copper_balance as cb

    m = {"pct": {}, "unclipped": {}, "kind_sum": {}, "curved": {}}
    monkeypatch.setattr(cb, "_gerber_cross_check", _raiser(FileNotFoundError("kicad-cli")))
    monkeypatch.setattr(cb, "_stats_cross_check", _raiser(FileNotFoundError("kicad-cli")))
    warns: list[str] = []
    check = cb._cross_checks(None, tmp_path, tmp_path, None, None, [], m, warns)
    _plain(check["gerber"])
    _plain(check["kicad_stats"])
    assert len(warns) == 1 and "did NOT run" in warns[0]

    monkeypatch.setattr(cb, "_gerber_cross_check", _boom)
    monkeypatch.setattr(cb, "_stats_cross_check", _boom)
    warns = []
    check = cb._cross_checks(None, tmp_path, tmp_path, None, None, [], m, warns)
    _marked(check["gerber"])
    _marked(check["kicad_stats"])
    loud = [w for w in warns if "defect in the check" in w]
    assert [w.split(":")[0] for w in loud] == ["gerber cross-check", "KiCad stats bound"]


def test_copper_balance_gerber_layer_sites(monkeypatch, tmp_path):
    pytest.importorskip("gerbonara")
    np = pytest.importorskip("numpy")
    from silkroute.core import zone_refill
    from silkroute.fab import copper_balance as cb

    cli = SimpleNamespace(export_gerbers=lambda *_a, **_k: SimpleNamespace(ok=True, stderr=""))
    monkeypatch.setattr(zone_refill, "copper_gerbers",
                        lambda _d: {"L1,F.Cu": tmp_path / "b-F_Cu.gtl"})
    board = np.ones((2, 2), dtype=bool)

    def run():
        return cb._gerber_cross_check(cli, tmp_path / "b.kicad_pcb", tmp_path, None, board,
                                      ["F.Cu"], {"F.Cu": 50.0}, 0.5)

    monkeypatch.setattr(cb, "_gerber_layer_mask", _raiser(SyntaxError("not a gerber")))
    rec = run()
    _plain(rec)
    assert rec["layer"] == "F.Cu" and rec["file"] == "b-F_Cu.gtl"

    monkeypatch.setattr(cb, "_gerber_layer_mask", _boom)
    rec = run()
    _marked(rec)
    assert rec["layer"] == "F.Cu" and rec["reason"].startswith("could not read the F.Cu gerber")

    # SR-3307's own case: a primitive the rasteriser choked on is a defect too.
    def primitive(*_a, **_k):
        try:
            _boom()
        except TypeError as exc:
            raise cb.GerberPrimitiveError(3, "b-F_Cu.gtl", "Arc(...)", exc) from exc

    monkeypatch.setattr(cb, "_gerber_layer_mask", primitive)
    rec = run()
    _marked(rec)
    assert rec["reason"].startswith("could not rasterise the F.Cu gerber — object 3 of")


def test_fab_package_zone_refill_site(monkeypatch, tmp_path):
    from silkroute.core import zone_refill
    from silkroute.fab import gerber_inspect, manufacturing

    monkeypatch.setattr(gerber_inspect, "gerbonara_available", lambda: True)
    pkg = SimpleNamespace(warnings=[], zone_refill=None)
    monkeypatch.setattr(zone_refill, "refill_delta", _raiser(FileNotFoundError("b.kicad_pcb")))
    manufacturing._check_zone_refill(pkg, None, tmp_path / "b.kicad_pcb", tmp_path, True)
    _plain(pkg.zone_refill)
    assert pkg.zone_refill["reason"] == "refill comparison failed: b.kicad_pcb"
    assert pkg.warnings == []

    monkeypatch.setattr(zone_refill, "refill_delta", _boom)
    manufacturing._check_zone_refill(pkg, None, tmp_path / "b.kicad_pcb", tmp_path, True)
    _marked(pkg.zone_refill)
    assert pkg.zone_refill["refill_zones"] is True
    assert len(pkg.warnings) == 1 and pkg.warnings[0].startswith("zone_refill: the check itself")


# --- the census ------------------------------------------------------------------

#: Keys whose ``False`` means "this did not run", and the verdict that says so.
_UNRUN_KEYS = {"checked", "ran", "refilled", "available"}
_UNRUN_VERDICTS = {"unchecked"}

#: Broad handlers still building an un-run record by hand: ``"file::function"``.
#: Empty since SR-3354 converted the two availability probes. Do not add to this —
#: route a new one through ``silkroute.core.unrun_check.unrun``.
LEDGER: set[str] = set()


def _is_broad(handler: ast.ExceptHandler) -> bool:
    kinds = handler.type
    if kinds is None:
        return True
    names = kinds.elts if isinstance(kinds, ast.Tuple) else [kinds]
    return any(getattr(n, "id", getattr(n, "attr", "")) in ("Exception", "BaseException")
               for n in names)


def _false(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value is False


def _builds_unrun_record(handler: ast.ExceptHandler) -> bool:
    for node in ast.walk(handler):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values, strict=True):
                if not isinstance(k, ast.Constant):
                    continue
                if k.value in _UNRUN_KEYS and _false(v):
                    return True
                if (k.value == "verdict" and isinstance(v, ast.Constant)
                        and v.value in _UNRUN_VERDICTS):
                    return True
        elif isinstance(node, ast.Call):
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            if name != "unrun" and any(kw.arg in _UNRUN_KEYS and _false(kw.value)
                                       for kw in node.keywords):
                return True
        elif isinstance(node, ast.Assign) and _false(node.value):
            for t in node.targets:
                if (isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)
                        and t.slice.value in _UNRUN_KEYS):
                    return True
    return False


def _hand_built_sites() -> set[str]:
    """``"file::function"`` for each broad handler that builds the record by hand.

    Walks every product root through ``product_files`` (SR-3087), so code in the
    legacy tree counts too and a move's alias is not read in place of the code.
    A file is named below ``packages/``, or by its repo path in the legacy tree.
    """
    found: set[str] = set()
    pkgs = REPO / "packages"
    for path in product_files().values():
        tree = ast.parse(path.read_text())
        owner: dict[ast.ExceptHandler, str] = {}
        for fn in ast.walk(tree):               # outer first: the innermost def wins
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for h in ast.walk(fn):
                    if isinstance(h, ast.ExceptHandler):
                        owner[h] = fn.name
        for h in ast.walk(tree):
            if (isinstance(h, ast.ExceptHandler) and _is_broad(h)
                    and _builds_unrun_record(h)):
                base = pkgs if pkgs in path.parents else REPO
                rel = path.relative_to(base).as_posix()
                found.add(f"{rel}::{owner.get(h, '<module>')}")
    return found


def test_no_new_hand_built_unrun_record():
    found = _hand_built_sites()
    new = sorted(found - LEDGER)
    assert not new, (
        "a broad `except Exception` builds a 'did not run' record by hand, so a "
        "TypeError in the check reads as 'not checked' (SR-3328). Build it with "
        f"silkroute.core.unrun_check.unrun(exc, expected=…): {new}")
    gone = sorted(LEDGER - found)
    assert not gone, f"converted (or moved): drop from LEDGER: {gone}"
