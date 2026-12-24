"""SR-2778 — the layout-ruler guard's verdict logic (``scripts/layout_ruler_guard.py``).

No KiCad, no router, no build: the comparison is exercised on hand rows and on the committed
SR-2546 rows of the SR-2542 planted-defect set, which is what shows the gate bites on legality
and stays silent on craft."""
from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "layout_ruler_guard.py"
spec = importlib.util.spec_from_file_location("layout_ruler_guard", SCRIPT)
G = importlib.util.module_from_spec(spec)
sys.modules["layout_ruler_guard"] = G
spec.loader.exec_module(G)

CLEAN = {"veto.unconnected": 0, "veto.drc_errors": 0, "fab.violations": 0,
         "placement.courtyard_overlaps": 0, "placement.pad_conflicts": 0,
         "craft.vias": 40, "craft.corners_90": 10, "craft.track_mm": 500.0,
         "plane.coverage": 0.9}
UNC, FABV = "veto.unconnected", "fab.violations"


def row(**cols):
    """CLEAN with dotted columns overridden: ``row(**{"craft.vias": 3})``."""
    return dict(CLEAN, **cols)


def test_identical_rows_pass_with_nothing_moved():
    c = G.compare("routed", [CLEAN, CLEAN], dict(CLEAN))
    assert c["verdict"] == "pass" and not c["failures"] and not c["noise"]
    assert {r["state"] for r in c["craft"].values()} <= {"same", "n/a"}


@pytest.mark.parametrize("col", sorted(G.LEGALITY))
def test_each_legality_column_fails_on_one_new_item(col):
    c = G.compare("routed", [CLEAN], row(**{col: 1}))
    assert c["verdict"] == "fail"
    assert [f["column"] for f in c["failures"]] == [col] and c["failures"][0]["new"] == 1


def test_unconnected_does_not_gate_an_unrouted_board():
    c = G.compare("placed", [row(**{UNC: 88})], row(**{UNC: 120}))
    assert c["verdict"] == "pass" and UNC not in c["legality"]
    worse = row(**{"placement.courtyard_overlaps": 1})
    assert G.compare("placed", [CLEAN], worse)["verdict"] == "fail"


def test_craft_never_gates_however_far_it_moves():
    worse = row(**{"craft.vias": 400, "craft.corners_90": 300, "craft.track_mm": 5000.0,
                   "plane.coverage": 0.1})
    c = G.compare("routed", [CLEAN], worse)
    assert c["verdict"] == "pass"
    moved = ("craft.vias", "craft.corners_90", "craft.track_mm", "plane.coverage")
    assert {c["craft"][k]["state"] for k in moved} == {"worse"}


def test_craft_materiality_floor():
    head = row(**{"craft.vias": 43, "craft.corners_90": 7, "plane.coverage": 0.86})
    c = G.compare("routed", [CLEAN], head)
    assert c["craft"]["craft.vias"]["state"] == "same"          # 3 of 40 is inside 10 %
    assert c["craft"]["craft.corners_90"]["state"] == "better"   # 3 of 10 is not
    assert c["craft"]["plane.coverage"]["state"] == "same"       # 0.04 < the 0.05 floor


def test_head_must_exceed_every_base_run():
    noisy = [row(**{UNC: 2}), row(**{UNC: 5})]
    assert G.compare("routed", noisy, row(**{UNC: 5}))["verdict"] == "pass"
    c = G.compare("routed", noisy, row(**{UNC: 6}))
    assert c["verdict"] == "fail" and c["noise"] == {UNC: 3}
    # an explicit allowance widens the band; the base spread widens a craft floor
    assert G.compare("routed", noisy, row(**{UNC: 6}), {UNC: 1})["verdict"] == "pass"
    spread = [row(**{"craft.vias": 40}), row(**{"craft.vias": 60})]
    c = G.compare("routed", spread, row(**{"craft.vias": 58}))
    assert c["craft"]["craft.vias"]["state"] == "same"


def test_what_could_not_be_checked_does_not_pass():
    assert G.compare("routed", [CLEAN], None)["verdict"] == "fail"             # no head board
    assert G.compare("routed", [None, None], CLEAN)["verdict"] == "no_verdict"  # no base board
    c = G.compare("routed", [CLEAN], row(**{FABV: None}))           # ruler raised on head only
    assert c["verdict"] == "fail" and c["failures"][0]["column"] == FABV
    c = G.compare("routed", [row(**{FABV: None})], row(**{FABV: None}))
    assert c["verdict"] == "pass" and any(FABV in n for n in c["notes"])


def test_report_states_the_blind_spots_and_the_verdict(tmp_path):
    head = row(**{"veto.drc_errors": 2, "craft.vias": 90})
    rep = {"title": "t", "notes": [], "wall_s": {},
           "boards": {"afe4ch@routed": G.compare("routed", [CLEAN], head)}}
    assert G.finish(rep, tmp_path) == 1
    md = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "FAIL" in md and "`craft.vias`" in md
    assert "crystal" in md and "connector-to-edge" in md and "daq_node" in md
    assert json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))["verdict"] == "fail"
    assert G.main(["report", str(tmp_path)]) == 1


def test_committed_planted_rows_fail_exactly_where_kicad_says_so():
    """The 47 SR-2542 variants against their clean board, from the committed SR-2546 rows: the
    guard fails the 12 that KiCad's DRC calls open (or in error) and passes the 35 that are
    legal and worse — the stated limit of a legality gate."""
    sys.path.insert(0, str(G.HARNESS))
    import layout_rulers as LR
    man = json.loads((G.PLANTED / "manifest.json").read_text(encoding="utf-8"))
    rows = json.loads(G.PLANTED_ROWS.read_text(encoding="utf-8"))["rows"]
    failed, passed = [], []
    for name, info in man["boards"].items():
        clean = LR.flat(rows[f"{name}/clean"])
        assert G.compare("routed", [clean], clean)["verdict"] == "pass"
        for v in info["variants"]:
            c = G.compare("routed", [clean], LR.flat(rows[f"{name}/{v['id']}"]))
            illegal = bool(v["drc"]["drc_errors"] or v["drc"]["unconnected"])
            assert (c["verdict"] == "fail") == illegal, (name, v["id"], c["failures"])
            (failed if illegal else passed).append(v["defect"])
    assert len(failed) == 12
    assert set(failed) == {"open_net", "decap_far_open", "gnd_pour_removed"}
    assert len(passed) == 35
    assert {"xtal_far", "connector_inboard", "power_narrowed", "ortho_jogs"} <= set(passed)


def test_legality_plants_are_pure_and_cover_the_gate():
    man = json.loads((G.PLANTED / "manifest.json").read_text(encoding="utf-8"))
    for info in man["boards"].values():
        text = (G.REPO / info["source"]).read_text(encoding="utf-8")
        plants = G.legality_plants(text)
        assert plants == G.legality_plants(text)
        assert {want for _ops, want in plants.values()} == set(G.LEGALITY) - {UNC}


def test_rule_severity_diff(tmp_path):
    def pro(name, sev):
        p = tmp_path / name
        doc = {"board": {"design_settings": {"rule_severities": sev}}}
        p.write_text(json.dumps(doc), encoding="utf-8")
        return p
    a = pro("a.kicad_pro", {"clearance": "error", "x": "warning"})
    b = pro("b.kicad_pro", {"clearance": "ignore", "x": "warning"})
    assert G.severities_changed(a, b) == {"clearance": ["error", "ignore"]}


def test_touched_sorts_a_diff_into_the_stage_that_answers_for_it():
    pkg = "kicad_mcp/kicad_mcp/"
    placed = [pkg + "authoring/pcb/board_placer.py", pkg + "authoring/project_builder_stages.py"]
    routed = [pkg + "autorouter/orchestrator.py"]
    t = G.touched(placed + routed + [pkg + "authoring/sch_gd/glue.py", "README.md", ""])
    assert t == {"placed": placed, "routed": routed}
    assert G.touched(["docs/notes.txt"]) == {"placed": [], "routed": []}
    # the guard checks itself
    assert G.touched(["kicad_mcp/scripts/layout_ruler_guard.py"])["placed"]


def test_a_route_cut_off_at_its_budget_cannot_fail_a_router_bound_column(tmp_path):
    """SR-2778: the same code routed three times on a loaded box gave 0 / 0 / 2 unconnected.
    Where a route was cut off at its time budget, a worse router-bound column is
    ``unresolved`` (exit 2), never a failure; the other gated columns still fail."""
    c = G.compare("routed", [CLEAN, CLEAN], row(**{UNC: 2}), budget_bound=True)
    assert c["verdict"] == "unresolved" and not c["failures"]
    assert [u["column"] for u in c["unresolved"]] == [UNC]
    assert c["legality"][UNC]["state"] == "UNRESOLVED"
    assert G.compare("routed", [CLEAN, CLEAN], row(**{UNC: 2}))["verdict"] == "fail"
    c = G.compare("routed", [CLEAN], row(**{UNC: 2, FABV: 1}), budget_bound=True)
    assert c["verdict"] == "fail" and [f["column"] for f in c["failures"]] == [FABV]
    assert G.compare("routed", [CLEAN], dict(CLEAN), budget_bound=True)["verdict"] == "pass"
    rep = {"title": "t", "notes": [], "wall_s": {}, "boards": {
        "a@routed": G.compare("routed", [CLEAN, CLEAN], row(**{UNC: 2}), budget_bound=True),
        "b@routed": G.compare("routed", [CLEAN], dict(CLEAN))}}
    assert G.finish(rep, tmp_path) == 2
    assert "UNRESOLVED" in (tmp_path / "report.md").read_text(encoding="utf-8")


def test_route_partial_reads_both_route_json_shapes(tmp_path):
    def rj(doc):
        p = tmp_path / "route.json"
        p.write_text(json.dumps(doc), encoding="utf-8")
        return p
    assert G._route_partial(rj({"ok": True, "partial": True}))
    assert G._route_partial(rj({"router_summary": {"timed_out": True}}))
    assert G._route_partial(rj({"router_summary": {"warnings": ["this is a PARTIAL board"]}}))
    assert not G._route_partial(rj({"ok": True, "partial": False, "router_summary": {}}))
    assert not G._route_partial(tmp_path / "missing.json")


def test_a_budget_spent_in_the_finish_counts_as_cut_off(tmp_path):
    """SR-2796: at 600 s daq_node's KRT finish ate the rest of the budget (``remaining_s`` 0)
    and ``autoroute`` said ``partial: False``. The guard reads the budget itself."""
    assert G._budget_spent({"partial": False, "budget": {"budget_s": 600.0, "remaining_s": 0.0}})
    assert not G._budget_spent({"budget": {"budget_s": 1800.0, "remaining_s": 600.8}})
    assert not G._budget_spent({})
    p = tmp_path / "route.json"
    p.write_text(json.dumps({"ok": True, "partial": False, "budget_spent": True}), encoding="utf-8")
    assert G._route_partial(p)


def test_autoroutes_own_budget_spent_flag_is_read_first():
    """SR-2970: ``autoroute`` names the stage the budget cut. That flag is the answer when
    present — a route that finished and was then graded to the wire (``remaining_s`` 0)
    is not cut off; the ``remaining_s`` reading is for results from before the flag."""
    spent = {"budget": {"budget_s": 600.0, "remaining_s": 0.0}}
    assert G._budget_spent({**spent, "budget_spent": "krt_finish"})
    assert not G._budget_spent({**spent, "budget_spent": None})
    assert G._budget_spent(spent)                                  # pre-SR-2970 result
    assert not G._budget_spent({"budget": {"remaining_s": 300.0}, "budget_spent": None})


def _fake_route(monkeypatch, tmp_path, result):
    """Run the ``_route`` worker with the router replaced: what it sees, what it writes."""
    from kicad_mcp.autorouter import freerouting
    from kicad_mcp.tools import routing
    seen = {}

    def autoroute(src, out_pcb, timeout_s):
        seen.update(env=G.os.environ.get(G.PASS_CAP_ENV), timeout_s=timeout_s,
                    old_env=G.os.environ.get(G.OLD_PASS_CAP_ENV))
        Path(out_pcb).write_text("(kicad_pcb)", encoding="utf-8")
        return result
    monkeypatch.setattr(G, "_assert_tree", lambda: "tree")
    monkeypatch.setattr(G, "_pin_kicad_python", lambda: None)
    monkeypatch.setattr(freerouting, "freerouting_busy", lambda: None)
    monkeypatch.setattr(routing, "autoroute", autoroute)
    monkeypatch.setenv(G.PASS_CAP_ENV, "/somewhere/fr_pass_caps.json")
    monkeypatch.setenv(G.OLD_PASS_CAP_ENV, "/somewhere/fr_pass_caps.json")
    src = tmp_path / "b.kicad_pcb"
    src.write_text("(kicad_pcb)", encoding="utf-8")
    src.with_suffix(".kicad_pro").write_text("{}", encoding="utf-8")
    src.with_suffix(".kicad_dru").write_text("(version 1)", encoding="utf-8")
    assert G.main(["_route", "--src", str(src), "--dir", str(tmp_path / "out")]) == 0
    return seen, json.loads((tmp_path / "out" / "route.json").read_text(encoding="utf-8"))


def test_every_route_runs_without_the_pass_cap_memo(monkeypatch, tmp_path):
    """SR-2796: the memo is box-wide state keyed on the DSN. On, base 1 learned a cap and base 2
    / head were launched capped (rp2040_min 12 vs 5 unconnected, identical code). The worker
    switches it off for its own route, whatever the caller's environment says, and routes at
    the guard's budget."""
    seen, res = _fake_route(monkeypatch, tmp_path, {"ok": True, "partial": False,
                                                    "budget": {"remaining_s": 0.0}})
    assert seen == {"env": "off", "old_env": "off", "timeout_s": 2400.0}
    assert res["fr_pass_caps"] == "off"
    assert res["budget_spent"] and res["partial"]
    # the routed board is graded under its own custom rules (#703)
    assert (tmp_path / "out" / "b.kicad_dru").read_text(encoding="utf-8") == "(version 1)"
    _, res = _fake_route(monkeypatch, tmp_path, {"ok": True, "budget": {"remaining_s": 600.0}})
    assert not res["budget_spent"] and not res["partial"]


# ------------------------------------------------------------------ custom rules (#703)
def _manifest_boards():
    man = json.loads((G.PLANTED / "manifest.json").read_text(encoding="utf-8"))
    return {n: G.REPO / info["source"] for n, info in man["boards"].items()}


def test_the_dru_plant_is_legal_by_every_rule_but_its_own():
    for src in _manifest_boards().values():
        text = src.read_text(encoding="utf-8")
        pro = json.loads(src.with_suffix(".kicad_pro").read_text(encoding="utf-8"))
        floor = pro["board"]["design_settings"]["rules"]["min_track_width"]
        ops, rules = G.dru_plant(text, floor)
        assert (ops, rules) == G.dru_plant(text, floor)
        assert [op["op"] for op in ops] == ["set_width"] and ops[0]["w"] >= floor
        assert "track_width" in rules
        variants = G._bite_boards(text, src.with_suffix(".kicad_pro"))
        assert variants["dru/track_width"] == (ops, "veto.drc_errors", rules, "dru/clean")
        assert variants["dru/track_width_no_rules"] == (ops, None, None, "clean")


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_the_ruler_sees_a_violation_only_the_custom_rules_name(tmp_path):
    sys.path[:0] = [str(G.HARNESS), str(G.PLANTED)]
    import layout_rulers as LR
    import pcbtext as P
    src = _manifest_boards()["afe4ch"]
    text = src.read_text(encoding="utf-8")
    variants = G._bite_boards(text, src.with_suffix(".kicad_pro"))
    got = {}
    for vid in ("dru/clean", "dru/track_width", "dru/track_width_no_rules"):
        ops, _want, rules, _against = variants[vid]
        d = tmp_path / vid
        d.mkdir(parents=True)
        board = d / src.name
        board.write_text(P.apply_ops(P.load(text), ops, vid) if ops else text, encoding="utf-8")
        shutil.copy(src.with_suffix(".kicad_pro"), d)
        if rules:
            board.with_suffix(".kicad_dru").write_text(rules, encoding="utf-8")
        # one work directory for all three: an earlier board's rules must not stay behind
        got[vid] = LR.refilled_copy(board, tmp_path / "work")[1]
    assert {k: (v["drc_errors"], v["custom_rules"]) for k, v in got.items()} == {
        "dru/clean": (0, True), "dru/track_width": (1, True),
        "dru/track_width_no_rules": (0, False)}


def test_custom_rules_changed_names_the_rules(tmp_path):
    def dru(name, *rules):
        p = tmp_path / name
        body = "".join(f'(rule "{n}"\n\t(constraint track_width (min {w}mm)))\n' for n, w in rules)
        p.write_text("(version 1)\n" + body, encoding="utf-8")
        return p
    a = dru("a.kicad_dru", ("keep", 0.2), ("edit me", 0.2), ("gone", 0.3))
    b = dru("b.kicad_dru", ("keep", 0.2), ("edit me", 0.1), ("new", 0.3))
    assert G.custom_rules_changed(a, a) == {}
    assert G.custom_rules_changed(a, b) == {
        "removed": ["gone"], "added": ["new"], "edited": ["edit me"]}
    assert G.custom_rules_changed(a, tmp_path / "none") == {"removed": ["edit me", "gone", "keep"]}


def test_sides_that_differ_only_in_custom_rules_are_measured_apart(monkeypatch, tmp_path):
    """The same board bytes under other custom rules are another DRC verdict: the two sides
    must not share a ruler row, and the report names the rule that moved."""
    base, head, out = tmp_path / "base", tmp_path / "head", tmp_path / "out"
    base.mkdir()
    head.mkdir()

    def run(tree, args, log, timeout):
        opt = dict(zip(args[1::2], args[2::2], strict=False))
        if args[0] == "_build":
            pcb = Path(opt["--dir"]) / f"{opt['--name']}.kicad_pcb"
            pcb.parent.mkdir(parents=True)
            pcb.write_text("(kicad_pcb)", encoding="utf-8")
            pcb.with_suffix(".kicad_pro").write_text("{}", encoding="utf-8")
            extra = '(rule "strict")\n' if tree == head else ""
            pcb.with_suffix(".kicad_dru").write_text("(version 1)\n" + extra, encoding="utf-8")
        else:
            dru = Path(opt["--pcb"]).with_suffix(".kicad_dru")
            strict = "strict" in dru.read_text(encoding="utf-8")
            Path(opt["--out"]).parent.mkdir(parents=True, exist_ok=True)
            cols = row(**{"veto.drc_errors": int(strict)})
            Path(opt["--out"]).write_text(json.dumps({"columns": cols}), encoding="utf-8")
        return 0
    monkeypatch.setattr(G, "_run", run)
    argv = ["refs", "--base", str(base), "--head", str(head), "--out", str(out)]
    assert G.main([*argv, "--boards", "afe4ch"]) == 1
    rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert rep["custom_rules_changed"] == {"afe4ch": {"added": ["strict"]}}
    assert "custom_rules_changed" in (out / "report.md").read_text(encoding="utf-8")
