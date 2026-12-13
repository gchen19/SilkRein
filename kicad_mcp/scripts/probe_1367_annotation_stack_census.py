#!/usr/bin/env python3
"""SR-1367 — what ``SELECTOR_ANNOTATION_STACK`` does to the corpus, bare vs flag.

``scoring._serialized_lex`` (the greedy fold's lex) scores through
``selection_lens_kwargs()``, which never opted into ``detect_annotation_stack``, so
the fold cannot see ``annotation_over_annotation``. The switch ranks the kind in
the objective. This census answers, per fixture:

* **static** (``--arm off``): at the RECORDED combo, built with the flag off, what
  the selector's own lex reads bare vs with the flag — i.e. how many caption
  mashes the fold is blind to on the sheet that ships (``sel_lex_bare`` /
  ``sel_lex_flag``) — and how many the SHIP frame carries (``ship_aoa``, the
  final emit scored with the detector on);
* **pick** (``--arm on``): with the flag ON for the whole process, the combo the
  production selector picks (``select_combo`` — registry + rescue, the same two
  steps the goldens record) against the recorded one (``moved``), and whether the
  recorded combo's emission itself changed (``emit_sha`` vs the off row — the
  lens is also consulted by gates INSIDE ``_run_once``);
* **control** (``--arm control``): ``select_combo`` with the flag OFF, for any
  mover — a pick that moves with the flag off too is a pre-existing drift
  (e.g. the known-red SR-1572 on lmr33630), not this flag.

One process per (fixture, arm) so the ON arm cannot inherit OFF's in-process
memo caches. Rows are JSONL, flushed as they land::

    python scripts/probe_1367_annotation_stack_census.py --list
    python scripts/probe_1367_annotation_stack_census.py --fixture rc_lowpass --arm off --out rows.jsonl
    python scripts/probe_1367_annotation_stack_census.py --fixture rc_lowpass --arm on  --out rows.jsonl
    python scripts/probe_1367_annotation_stack_census.py --summarize rows.jsonl
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
for p in (str(PKG), str(HERE), str(PKG / "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

ARMS = ("off", "on", "control")


def _ship_aoa(sch_text: str, spec) -> dict:
    """Ship-frame lex with the detector on, and its ``annotation_over_annotation``
    count (the kind the fold is blind to, on the sheet the user receives)."""
    import tempfile

    from kicad_mcp.authoring.sch.boundary_score import ViolationKind, score_schematic
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "s.kicad_sch"
        p.write_text(sch_text)
        sc = score_schematic(p, spec=spec, detect_annotation_stack=True)
    n = sum(1 for v in sc.all() if v.kind == ViolationKind.ANNOTATION_OVER_ANNOTATION)
    return {"lex": list(sc.lex_tuple()), "aoa": n}


def _sel_lex(fixture: str, combo: dict, circuit) -> list | None:
    from kicad_mcp.authoring.sch_gd.scoring import _serialized_lex
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.verification.golden import load_spec
    lt = _serialized_lex(cached_run_once(load_spec(fixture), combo), circuit)
    return list(lt) if lt is not None else None


def run_one(fixture: str, arm: str) -> dict:
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd import scoring
    from kicad_mcp.authoring.sch_gd.verification.golden import (
        GOLDEN_DIR,
        emit_fixed,
        load_spec,
        select_combo,
    )
    row: dict = {"fixture": fixture, "arm": arm}
    spec = load_spec(fixture)
    circuit = parse_spec(spec, strict=False)
    recorded = json.loads((GOLDEN_DIR / f"{fixture}.combo.json").read_text())["combo"]
    row["recorded"] = recorded
    scoring.SELECTOR_ANNOTATION_STACK = arm == "on"
    t0 = time.time()
    try:
        if arm == "control":
            row["picked"] = select_combo(fixture)
            row["moved"] = row["picked"] != recorded
        else:
            txt = emit_fixed(fixture, recorded)
            row["emit_sha"] = hashlib.sha256(txt.encode()).hexdigest()[:16]
            row["ship"] = _ship_aoa(txt, spec)
            if arm == "off":
                row["sel_lex_bare"] = _sel_lex(fixture, recorded, circuit)
                scoring.SELECTOR_ANNOTATION_STACK = True   # same build, flag lens
                row["sel_lex_flag"] = _sel_lex(fixture, recorded, circuit)
            else:
                row["sel_lex_flag"] = _sel_lex(fixture, recorded, circuit)
                row["picked"] = select_combo(fixture)
                row["moved"] = row["picked"] != recorded
                if row["moved"]:
                    t2 = emit_fixed(fixture, row["picked"])
                    row["picked_ship"] = _ship_aoa(t2, spec)
                    row["picked_sel_lex_flag"] = _sel_lex(fixture, row["picked"], circuit)
    finally:
        scoring.SELECTOR_ANNOTATION_STACK = False
    row["secs"] = round(time.time() - t0, 1)
    return row


def _fixtures() -> list[str]:
    from kicad_mcp.authoring.sch_gd.verification.golden import GOLDEN_DIR, list_fixtures
    routine = set(list_fixtures())
    names = sorted(p.name[:-len(".combo.json")] for p in GOLDEN_DIR.glob("*.combo.json"))
    return [n for n in names if n in routine]


def summarize(path: str) -> int:
    rows: dict[tuple, dict] = {}
    for line in Path(path).read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            rows[(r["fixture"], r["arm"])] = r        # last row per (fixture, arm) wins
    fx = sorted({f for f, _ in rows})
    errs = [(k, r["error"]) for k, r in rows.items() if "error" in r]
    blind, movers, emit_moved = [], [], []
    print("| fixture | recorded | sel lex bare | sel lex flag | ship aoa | picked (flag on) | moved | control |")
    print("|---|---|---|---|---|---|---|---|")
    for f in fx:
        off, on, ctl = rows.get((f, "off"), {}), rows.get((f, "on"), {}), rows.get((f, "control"), {})
        bare, flag = off.get("sel_lex_bare"), off.get("sel_lex_flag")
        if bare is not None and flag is not None and bare != flag:
            blind.append(f)
        if on.get("moved"):
            movers.append(f)
        if off.get("emit_sha") and on.get("emit_sha") and off["emit_sha"] != on["emit_sha"]:
            emit_moved.append(f)
        rec = ",".join(sorted(k for k, v in (off or on).get("recorded", {}).items() if v)) or "{}"
        pk = ",".join(sorted(k for k, v in on.get("picked", {}).items() if v)) if "picked" in on else "?"
        c = "" if not ctl else ("moves OFF too" if ctl.get("moved") else "stays OFF")
        print(f"| {f} | {rec} | {bare} | {flag} | {off.get('ship', {}).get('aoa')} | "
              f"{pk if on.get('moved') else '='} | {'**yes**' if on.get('moved') else 'no'} | {c} |")
    n_off = sum(1 for f in fx if (f, "off") in rows and "error" not in rows[(f, "off")])
    n_on = sum(1 for f in fx if (f, "on") in rows and "error" not in rows[(f, "on")])
    print()
    print(f"fixtures: {len(fx)}  off rows ok: {n_off}  on rows ok: {n_on}  errors: {len(errs)}")
    print(f"selector lex blind to aoa at recorded combo: {len(blind)}  {blind}")
    print(f"ship-frame fixtures carrying aoa: "
          f"{sum(1 for f in fx if rows.get((f, 'off'), {}).get('ship', {}).get('aoa'))}  "
          f"instances: {sum(rows.get((f, 'off'), {}).get('ship', {}).get('aoa') or 0 for f in fx)}")
    print(f"picks moved with flag ON: {len(movers)}  {movers}")
    print(f"recorded-combo emission changed with flag ON: {len(emit_moved)}  {emit_moved}")
    for k, e in errs:
        print(f"ERROR {k}: {e}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture")
    ap.add_argument("--arm", choices=ARMS, default="off")
    ap.add_argument("--out")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--summarize")
    a = ap.parse_args(argv)
    if a.list:
        print("\n".join(_fixtures()))
        return 0
    if a.summarize:
        return summarize(a.summarize)
    if not a.fixture:
        ap.error("--fixture, --list or --summarize")
    try:
        row = run_one(a.fixture, a.arm)
    except Exception as e:  # noqa: BLE001 — one fixture's crash is one row
        row = {"fixture": a.fixture, "arm": a.arm, "error": f"{type(e).__name__}: {e}"}
    line = json.dumps(row, default=str)
    print(line, flush=True)
    if a.out:
        with open(a.out, "a") as fh:
            fh.write(line + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
