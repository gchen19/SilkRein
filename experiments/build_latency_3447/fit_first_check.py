"""SR-3447 item 6 — is the early board verdict the late one?

Builds a corpus of specs at several requested outlines, with the board placer on
and off, through the MCP tool function, on whichever tree is on ``PYTHONPATH``
(``run_fit_check.sh`` sets it), and writes one JSON row per build:

* ``ok`` / ``reason`` / ``outline_fit`` / ``board_verdict_first`` of the result;
* the sha256 of every file the build left (``.kicad_pro`` / ``.kicad_sch`` /
  ``.kicad_pcb`` / lock / ``.kicad_dru``);
* ``precheck`` — on a tree that has the SR-3447 pre-check, the ``outline_fit`` it
  computed BEFORE the schematic stage (recorded by wrapping
  ``board_emit.board_outline_verdict``), whatever its severity;
* wall and CPU seconds, with the load beside them.

``compare`` then holds the head rows against the base rows:

* every head build the pre-check let through: its ``precheck`` equals the late
  ``outline_fit`` of the same build, and every file is byte-identical to base's;
* every head build refused early: base refused the same build late, with the same
  ``reason`` text and the same ``outline_fit``.

The schematic search is pinned (``sch_gd_levers={}``, one pass) in the size sweep,
on both trees: the board does not read the sheet's drawing, and an unpinned sweep
of 40 builds x 2 trees would be hours. The 16 SR-3260 builds (unpinned, full
selection) are compared by ``replay.py``'s file hashes instead.

    run_fit_check.sh <tree> <out.jsonl>
    python fit_first_check.py compare base.jsonl head.jsonl
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))

# (name, path, how to read it). Each is a spec an agent or a test actually built.
_SOURCES = [
    ("rc_filter_masked", "kicad_mcp/tests/data/build_latency_3260/rc_filter_masked.json", "case"),
    ("oos_reroute", "kicad_mcp/tests/data/build_latency_3260/oos_reroute.json", "case"),
    ("rp2040_flash_gpio", "kicad_mcp/tests/datasets/cross_sheet/rp2040_flash_gpio.spec.json",
     "spec"),
    ("ecc83", "kicad_mcp/tests/fixtures/demo_regen/ecc83/spec.json", "spec"),
    ("usb_hs_si_3", "kicad_mcp/tests/data/lever_budget_3277/usb_hs_si_3.json", "case"),
    ("soc_bringup_straps_1", "experiments/build_latency_3260/cases/soc_bringup_straps.json",
     "panel1"),
]
# Outline as a fraction of the reference size (the spec's own, else the placed
# board's derived outline).
_SCALES = (1.5, 1.0, 0.75, 0.5)


def _load(kind: str, path: str) -> tuple[dict, dict]:
    d = json.load(open(os.path.join(REPO, path)))
    if kind == "case":
        return d["spec"], dict(d.get("kwargs") or {})
    if kind == "panel1":
        b = d["builds"][1]
        return b["spec"], dict(b["kwargs"])
    return d, {}


def _cpu() -> float:
    return sum(os.times()[:4])


def _hashes(out: str) -> dict:
    got = {}
    for root, _dirs, files in os.walk(out):
        for f in sorted(files):
            if f.endswith((".kicad_pro", ".kicad_sch", ".kicad_pcb", ".json", ".kicad_dru")):
                p = os.path.join(root, f)
                got[os.path.relpath(p, out)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    return got


def _reference_size(spec: dict) -> list[float]:
    """The spec's own requested size; ``oos_reroute`` asks for none and is given the
    30 x 20 mm of the other small panel spec."""
    return list((spec.get("board") or {}).get("size_mm") or [30.0, 20.0])


def cases(authoring) -> list[dict]:
    rows = []
    for name, path, kind in _SOURCES:
        spec, kwargs = _load(kind, path)
        kwargs.pop("lever_budget_seconds", None)
        ref = _reference_size(spec)
        for place in (True, False):
            for k in _SCALES:
                s = copy.deepcopy(spec)
                s.setdefault("board", {"layers": 2})
                s["board"]["size_mm"] = [round(ref[0] * k, 1), round(ref[1] * k, 1)]
                kw = {**kwargs, "place_board": place, "sch_gd_levers": {}}
                rows.append({"id": f"{name}|place={place}|x{k}", "spec": s, "kwargs": kw})
    return rows


def run(out_jsonl: str, only: str | None = None) -> None:
    from kicad_mcp.tools import authoring
    try:
        from silkroute.layout.authoring.pcb import board_emit
        orig = board_emit.board_outline_verdict
    except (ImportError, AttributeError):
        board_emit, orig = None, None
    seen: list = []
    timed: list = []
    try:
        from silkroute.authoring.authoring import project_builder
        orig_first = project_builder.outline_error_first
    except (ImportError, AttributeError):
        orig_first = None
    if orig_first is not None:
        def timed_first(*a, **k):
            w, c = time.perf_counter(), _cpu()
            try:
                return orig_first(*a, **k)
            finally:
                timed.append((time.perf_counter() - w, _cpu() - c))
        project_builder.outline_error_first = timed_first
    if orig is not None:
        def wrapped(*a, **k):
            fit = orig(*a, **k)
            seen.append(copy.deepcopy(fit))
            return fit
        board_emit.board_outline_verdict = wrapped
    with open(out_jsonl, "a") as fh:
        for c in cases(authoring):
            if only and only not in c["id"]:
                continue
            seen.clear()
            timed.clear()
            out = tempfile.mkdtemp(prefix="ffc_")
            load0 = os.getloadavg()[0]
            w0, c0 = time.perf_counter(), _cpu()
            try:
                res = authoring.build_project(c["spec"], out, **c["kwargs"])
            except Exception as exc:     # noqa: BLE001 — recorded, compared
                res = {"ok": None, "raised": f"{type(exc).__name__}: {str(exc)[:300]}"}
            row = {"id": c["id"], "size_mm": c["spec"]["board"]["size_mm"],
                   "wall_s": round(time.perf_counter() - w0, 2),
                   "cpu_s": round(_cpu() - c0, 2), "load": [load0, os.getloadavg()[0]],
                   "ok": res.get("ok"), "raised": res.get("raised"),
                   "reason": res.get("reason"), "outline_fit": res.get("outline_fit"),
                   "board_verdict_first": res.get("board_verdict_first", False),
                   "pipeline_runs": res.get("pipeline_runs"),
                   "precheck": seen[0] if seen else "not run",
                   "precheck_wall_s": round(timed[0][0], 3) if timed else None,
                   "precheck_cpu_s": round(timed[0][1], 3) if timed else None,
                   "files": _hashes(out)}
            shutil.rmtree(out, ignore_errors=True)
            fh.write(json.dumps(row) + "\n")
            fh.flush()
            fit = row["outline_fit"] or {}
            print(f"{c['id']:40s} ok={row['ok']} early={row['board_verdict_first']} "
                  f"sev={fit.get('severity')} wall={row['wall_s']} cpu={row['cpu_s']} "
                  f"pre={row['precheck_wall_s']} "
                  f"load={load0:.0f}", flush=True)


def compare(base_jsonl: str, head_jsonl: str) -> int:
    base = {json.loads(ln)["id"]: json.loads(ln) for ln in open(base_jsonl)}
    head = {json.loads(ln)["id"]: json.loads(ln) for ln in open(head_jsonl)}
    bad = 0
    n_early = n_pass = n_fit_err_late = 0
    for cid, h in head.items():
        b = base.get(cid)
        if b is None:
            print(f"MISSING in base: {cid}")
            bad += 1
            continue
        if h["board_verdict_first"]:
            n_early += 1
            same = (b["ok"] is False and b["reason"] == h["reason"]
                    and b["outline_fit"] == h["outline_fit"])
            print(f"{'ok ' if same else 'BAD'} early   {cid}: base ok={b['ok']} "
                  f"{b['wall_s']} s -> head {h['wall_s']} s")
            bad += not same
            continue
        n_pass += 1
        sev = (h["outline_fit"] or {}).get("severity")
        n_fit_err_late += sev == "error"
        pre_ok = h["precheck"] == "not run" or h["precheck"] == h["outline_fit"]
        # ``<name>.kicad_mcp.reuse.json`` (SR-3313) keys the sheet cache on a digest of
        # the installed SOURCE, so it differs between any two trees by design.
        def _emitted(f):
            return {k: v for k, v in f.items() if not k.endswith(".reuse.json")}
        files_ok = _emitted(h["files"]) == _emitted(b["files"])
        res_ok = (h["ok"] == b["ok"] and h["reason"] == b["reason"]
                  and h["outline_fit"] == b["outline_fit"])
        ok = pre_ok and files_ok and res_ok
        bad += not ok
        print(f"{'ok ' if ok else 'BAD'} through {cid}: precheck=="
              f"{'n/a' if h['precheck'] == 'not run' else pre_ok} files=={files_ok} "
              f"result=={res_ok} late sev={sev} base {b['wall_s']} s head {h['wall_s']} s")
    print(f"\n{len(head)} builds: {n_early} refused early, {n_pass} went through "
          f"({n_fit_err_late} of those with a late outline error); {bad} mismatches")
    return 1 if bad else 0


if __name__ == "__main__":
    if sys.argv[1] == "compare":
        sys.exit(compare(sys.argv[2], sys.argv[3]))
    run(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
