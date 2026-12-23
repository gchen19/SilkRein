"""#592 — score electrical-characteristics tables against hand-checked ones.

    python -m silkrein.parts.extraction.ec_bench --dry-run --pdfs DIR
    python -m silkrein.parts.extraction.ec_bench --score DIR
    python -m silkrein.parts.extraction.ec_bench --pdfs DIR --out DIR \\
        --max-usd 5 --key-file FILE

``--dry-run`` prints what the model pass would cost and calls nothing. ``--score``
grades tables that are already in a directory, whoever filled them in, for free. A
paid run refuses to start without both ``--max-usd`` and ``--key-file``, or when
the worst case of all its parts is above ``--max-usd``; each part's measured cost is
in the report. The key goes into that client and nowhere else.

**The truth** is ``kicad_mcp/tests/datasets/ec_bench_592``: five op-amps and five
regulators, read twice by an agent, checked by no person. Each file is a table of
the usual format with the rows that measure one of today's quantities, plus the
datasheet's URL and SHA-256 (no PDF is in the repo; one that changed since is
skipped). ``either_way`` holds the rows where the choice of quantity is arguable
(a regulator's current limit as ``output_current``): giving one is no error and leaving
it out is none.

**The score** keeps five things apart, per part and in total:

``rows``        truth rows found, ``missing``, and ``extra`` (a row given a quantity
                the truth does not give it, or of another part)
``values``      min / typ / max of the rows found: right, wrong, left out, invented
``units``       of the rows found: 10 kHz for 10 MHz is a right value, wrong unit
``conditions``  the numbers in the conditions, unit applied: found, left out, extra.
                The table-wide ones ("at TA = 25 C") count: a row stands alone in
                triage. Words ("not switching", "VCM = VS / 2") are not compared
``measured_at`` the conditions triage compares (supply, load, temperature …), as it
                reads them from a row: right, wrong, left out, extra

A row without a quantity, or with one the truth was not read for (:data:`SCOPE`),
is not scored.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from silkrein.core.pin_limits import find_cached
from silkrein.parts.extraction import ec_table_tool as tool
from silkrein.parts.extraction import electrical_characteristics as EC
from silkrein.parts.extraction import electrical_characteristics_extractor as X
from silkrein.parts.extraction.model_config import DEFAULT_EXTRACTION_MODEL
from silkrein.parts.footprints.triage_conditions import read_conditions
from silkrein.parts.footprints.triage_units import _same

__all__ = ["condition_numbers", "load_truth", "main", "score_table", "total"]

BOUNDS = ("min", "typ", "max")
#: The quantities the truth files were read for. A row with one that was added to
#: ``QUANTITIES`` later is not scored, rather than counted as extra.
SCOPE = frozenset({
    "cmrr_db", "dropout_voltage", "gain_bandwidth_hz", "input_bias_current",
    "input_noise_density_nv_sqrthz", "input_offset_current", "input_offset_voltage",
    "input_voltage_max", "input_voltage_min", "output_current", "output_voltage",
    "output_voltage_accuracy", "psrr_db", "quiescent_current",
    "quiescent_current_per_channel", "slew_rate_v_per_us", "supply_voltage_v",
    "switch_current_limit"})
#: A number and its unit. Not the 2 of ``VS / 2`` or of ``VSEL2``.
_FACT = re.compile(r"(?<![\w.])(?<!/)(?<!/ )(\d+(?:\.\d+)?)(?:\s*(?!to\b)([^\W\d_]+))?")
_DASHES = "-\u2013\u2212"
_RANGE = re.compile(rf"\s*(?:to|[{_DASHES}])\s*[+±{_DASHES}]?")


def truth_dir() -> Path:
    return (Path(__file__).resolve().parents[6]
            / "kicad_mcp" / "tests" / "datasets" / "ec_bench_592")


def load_truth(directory: Path | str | None = None) -> list[dict]:
    """The truth files as dicts, both row lists checked like any table's."""
    out = []
    for f in sorted(Path(directory or truth_dir()).glob(f"*{EC.FILE_SUFFIX}")):
        d = json.loads(f.read_text(encoding="utf-8"))
        for key in ("parameters", "either_way"):
            if d.get(key):
                d[key] = EC.table_from_dict({**d, "parameters": d[key]}).parameters
        out.append(d)
    return out


def condition_numbers(text: str | None) -> set[float]:
    """The numbers in a conditions text, scaled by their units: ``10 kHz`` →
    ``10000``. In ``1 to 300 mA`` the first takes the unit of the second. Signs are
    dropped: the same datasheet prints ``-40`` with three different dashes."""
    text = text or ""
    out, scale, after = set(), 1.0, None
    for m in reversed(list(_FACT.finditer(text))):
        one = EC.row_quantity(1.0, m[2]) if m[2] else None
        if one is not None:
            scale = one.value
        elif m[2] or after is None or not _RANGE.fullmatch(text, m.end(), after.start()):
            scale = 1e3 if m[2] == "k" else 1.0
        out.add(float(f"{float(m[1]) * scale:.6g}"))
        after = m
    return out


def _compare(truth: dict, got: dict) -> dict:
    """One matched pair: each bound's verdict, the unit's, and the conditions'."""
    want_u, got_u = (EC.row_quantity(1.0, r["unit"]) for r in (truth, got))
    unit = want_u is not None and got_u is not None and want_u == got_u
    values = {}
    for b in BOUNDS:
        t, g = truth[b], got[b]
        if t is None and g is None:
            continue
        if t is None or g is None:
            values[b] = "invented" if t is None else "left_out"
        else:                           # a sign carries no information for a magnitude
            values[b] = "right" if _same(abs(t), abs(g)) or (
                want_u is not None and got_u is not None and want_u.unit == got_u.unit
                and _same(abs(t) * want_u.value, abs(g) * got_u.value)) else "wrong"
    # 300 µV for 0.3 mV is one value in another unit, not a wrong unit
    rescaled = not unit and want_u is not None and got_u is not None and any(
        truth[b] is not None and got[b] is not None and truth[b] != 0
        and _same(abs(truth[b]) * want_u.value, abs(got[b]) * got_u.value) for b in BOUNDS)
    want_c, got_c = (condition_numbers(r["conditions"]) for r in (truth, got))
    return {"values": values, "unit": unit or rescaled,
            "conditions": {"found": len(want_c & got_c), "left_out": sorted(want_c - got_c),
                           "extra": sorted(got_c - want_c)},
            "measured_at": _compare_measured_at(truth, got)}


def _compare_measured_at(truth: dict, got: dict) -> dict:
    want, have = (read_conditions(r["conditions"], r.get("measured_at")).spans
                  for r in (truth, got))
    both = [want[k] == have[k] for k in want.keys() & have.keys()]
    return {"right": sum(both), "wrong": len(both) - sum(both),
            "left_out": len(want.keys() - have.keys()), "extra": len(have.keys() - want.keys())}


def _closeness(c: dict) -> tuple:
    right = sum(v == "right" for v in c["values"].values())
    return (right - len(c["values"]), right, c["unit"],
            c["conditions"]["found"] - len(c["conditions"]["left_out"])
            - len(c["conditions"]["extra"]))


def _pairs(truth: list[dict], got: list[dict]) -> list[tuple[int, int, dict]]:
    """Truth rows matched to extracted rows of the same quantity, closest first. A
    pair shares at least one value or all of its conditions."""
    options = [(_closeness(c), -i, -j, c) for i, t in enumerate(truth)
               for j, g in enumerate(got) if t["quantity"] == g["quantity"]
               for c in [_compare(t, g)]
               if "right" in c["values"].values()
               or not (c["conditions"]["left_out"] or c["conditions"]["extra"])]
    out: list[tuple[int, int, dict]] = []
    for _, i, j, c in sorted(options, key=lambda o: o[:3], reverse=True):
        if all(-i != a and -j != b for a, b, _ in out):
            out.append((-i, -j, c))
    return sorted(out, key=lambda p: p[:2])


def _name(r: dict) -> str:
    bounds = "/".join("-" if r[b] is None else f"{r[b]:g}" for b in BOUNDS)
    return f"{r['quantity']} {bounds} {r['unit']} ({r['conditions'] or 'no conditions'})"


def score_table(truth: dict, table: EC.ECTable) -> dict:
    """``table`` against one truth file. See the module text for what is counted."""
    must, may = truth["parameters"], truth.get("either_way") or []
    got = [r for r in table.parameters if r["quantity"] in SCOPE]
    pairs = _pairs(must + may, got)
    scored = [(i, j, c) for i, j, c in pairs if i < len(must)]
    used, found = {j for _, j, _ in pairs}, {i for i, _, _ in scored}
    values = [v for _, _, c in scored for v in c["values"].values()]
    return {
        "mpn": truth["mpn"],
        "rows": {"truth": len(must), "found": len(scored),
                 "missing": [_name(r) for i, r in enumerate(must) if i not in found],
                 "extra": [_name(r) for j, r in enumerate(got) if j not in used]},
        "values": {k: values.count(k) for k in ("right", "wrong", "left_out", "invented")},
        "units": {"right": sum(c["unit"] for *_, c in scored),
                  "wrong": sum(not c["unit"] for *_, c in scored)},
        "conditions": {
            "rows_right": sum(not (c["conditions"]["left_out"] or c["conditions"]["extra"])
                              for *_, c in scored),
            "found": sum(c["conditions"]["found"] for *_, c in scored),
            "left_out": sum(len(c["conditions"]["left_out"]) for *_, c in scored),
            "extra": sum(len(c["conditions"]["extra"]) for *_, c in scored)},
        "measured_at": {k: sum(c["measured_at"][k] for *_, c in scored)
                        for k in ("right", "wrong", "left_out", "extra")},
        "wrong_rows": [{"truth": _name(must[i]), "table": _name(got[j])} for i, j, c in scored
                       if not c["unit"] or set(c["values"].values()) - {"right"}],
    }


def total(scores: list[dict]) -> dict:
    """The parts' counts added up; a list counts as its length."""
    return {part: {k: sum(len(s[part][k]) if isinstance(s[part][k], list) else s[part][k]
                          for s in scores) for k in scores[0][part]}
            for part in ("rows", "values", "units", "conditions", "measured_at")} if scores else {}


# --- the runs ---------------------------------------------------------------

def _pdf(truth: dict, pdfs: Path, fetch: Callable[..., Any]) -> tuple[Path | None, str]:
    """The part's datasheet in ``pdfs``, downloaded when it is not there. One that
    is not the file the truth was read from is no use."""
    pdf = pdfs / f"{truth['mpn']}.pdf"
    got = fetch(truth["source"]["url"], pdf)
    if not got.ok:
        return None, f"no PDF: {got.error}"
    if hashlib.sha256(pdf.read_bytes()).hexdigest() != truth["source"]["sha256"]:
        return None, "this PDF is not the revision the truth was read from"
    return pdf, ""


def _score_run(truths: list[dict], out: Path,
               failed: dict[str, str]) -> tuple[list[dict], list[str]]:
    """The tables this run wrote. One of an earlier run may lie beside them, under the
    name of a part that failed now, and is not this run's."""
    scores, skipped = _score_dir([t for t in truths if t["mpn"] not in failed], out)
    return scores, [*skipped, *(f"{mpn}: {why}" for mpn, why in failed.items())]


def _score_dir(truths: list[dict], directory: Path) -> tuple[list[dict], list[str]]:
    scores, skipped = [], []
    for t in truths:
        held = find_cached(EC.cache_path(directory, t["mpn"]), t["mpn"])
        if held is None:
            skipped.append(f"{t['mpn']}: no table in {directory}")
        else:
            scores.append(score_table(t, EC.load_ec_json(held)))
    return scores, skipped


def _extract(jobs: list[tuple[dict, Path, dict]], out: Path, model: str,
             client: Any) -> tuple[dict[str, float | None], dict[str, str], dict[str, str | None]]:
    """Run the model pass on every job into ``out``: ``{mpn: usd}``, ``None`` for a
    call that broke off before it told its usage, ``{mpn: why}`` for each part
    without a table, and the model that each answer names. A table that cannot
    be written ends the run."""
    from silkrein.parts.extraction.pin_limits_run import measured_usd
    cost: dict[str, float | None] = {}
    failed: dict[str, str] = {}
    answered: dict[str, str | None] = {}
    stopped = False
    for truth, pdf, est in jobs:
        if stopped:
            failed[truth["mpn"]] = "not run: the table before it could not be written"
            continue
        res: dict = {}

        def run(path: Path, _res: dict = res, **kw: Any) -> dict:
            _res.update(X.extract_electrical_characteristics(
                path, client=client, model=model, **kw))
            return _res

        table, error = X.datasheet_characteristics(pdf, mpn=truth["mpn"], extractor=run)
        usd = None if res.get("usage_unknown") else measured_usd(res, model)
        cost[truth["mpn"]] = usd
        answered[truth["mpn"]] = res.get("model_reported")
        if table is not None:
            try:
                EC.save_ec(table, out)
            except OSError as e:
                stopped, error = True, f"extracted, and could not be written: {e}"
        if error:
            failed[truth["mpn"]] = error
        shown = f"cost unknown, at most ${est['usd_worst']}" if usd is None else f"${usd:.3f}"
        print(f"  {truth['mpn']}: {error or 'ok'}  {shown}", flush=True)
    return cost, failed, answered


def _print(scores: list[dict], skipped: list[str], usd: dict[str, float | None]) -> None:
    for s in [*scores, {"mpn": "TOTAL", **total(scores)}] if scores else []:
        r, v, u, c, m = (s[k] for k in ("rows", "values", "units", "conditions", "measured_at"))
        missing, extra = (len(x) if isinstance(x, list) else x
                          for x in (r["missing"], r["extra"]))
        print(f"  {s['mpn']:<10} rows {r['found']}/{r['truth']} (missing {missing}, extra "
              f"{extra})  values {v['right']} right, {v['wrong']} wrong, {v['left_out']} left "
              f"out, {v['invented']} invented  units {u['right']}/{u['right'] + u['wrong']}  "
              f"conditions {c['rows_right']}/{r['found']} rows, numbers {c['found']}/"
              f"{c['found'] + c['left_out']} (extra {c['extra']})  measured_at {m['right']} "
              f"right, {m['wrong']} wrong, {m['left_out']} left out, {m['extra']} extra")
    for line in skipped:
        print(f"  SKIPPED {line}")
    if usd:
        unknown = [m for m, v in usd.items() if v is None]
        print(f"  cost ${sum(v or 0 for v in usd.values()):.3f}"
              + (f", and an unknown cost for {', '.join(unknown)}" if unknown else ""))


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m silkrein.parts.extraction.ec_bench",
                                 description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("mpns", nargs="*", help="only these parts (default: all)")
    ap.add_argument("--truth", type=Path, help="directory of hand-checked tables")
    ap.add_argument("--score", type=Path, metavar="DIR", help="score the tables in DIR; free")
    ap.add_argument("--dry-run", action="store_true", help="print the cost; calls nothing")
    ap.add_argument("--pdfs", type=Path, help="where the datasheets are, or are downloaded to")
    ap.add_argument("--out", type=Path, help="where a paid run writes its tables and report")
    ap.add_argument("--max-usd", type=float, help="required for a paid run")
    ap.add_argument("--key-file", type=Path, help="required for a paid run")
    ap.add_argument("--model", default=DEFAULT_EXTRACTION_MODEL)
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    return ap


def main(argv: list[str] | None = None, *, fetch: Callable[..., Any] | None = None) -> int:
    ap = _parser()
    a = ap.parse_args(argv)
    logging.getLogger("pypdf").setLevel(logging.ERROR)      # font warnings
    truths = [t for t in load_truth(a.truth) if not a.mpns or t["mpn"] in a.mpns]
    if not truths:
        ap.error("no truth table for these parts")
    usd: dict[str, float | None] = {}
    answered: dict[str, str | None] = {}
    if a.score is not None:
        scores, skipped = _score_dir(truths, a.score)
    else:
        if not a.dry_run and (a.max_usd is None or a.key_file is None or a.out is None):
            ap.error("a paid run needs --max-usd, --key-file and --out (try --dry-run first)")
        if a.pdfs is None:
            ap.error("--pdfs: where are the datasheets?")
        from silkrein.parts.datasheets import fetch as _fetch
        found = [(t, *_pdf(t, a.pdfs, fetch or _fetch)) for t in truths]
        skipped = [f"{t['mpn']}: {why}" for t, pdf, why in found if pdf is None]
        jobs = [(t, pdf, tool.estimate(len(X.find_ec_pages(pdf) or []), a.model))
                for t, pdf, _ in found if pdf is not None]
        worst = _print_estimate(jobs, skipped)
        if a.dry_run:
            return 0
        if worst is None or not worst <= a.max_usd:     # so that a NaN is refused
            print(f"REFUSED: worst case {worst} is not within --max-usd {a.max_usd}")
            return 3
        if problem := tool.cannot_write(a.out):
            print(f"REFUSED: {problem}")
            return 3
        import anthropic
        client = anthropic.Anthropic(api_key=a.key_file.expanduser().read_text().strip())
        usd, failed, answered = _extract(jobs, a.out, a.model, client)
        scores, more = _score_run([t for t, *_ in jobs], a.out, failed)
        skipped += more
    report = {"model": a.model if usd else None, "model_reported": answered,
              "usd": usd, "total": total(scores),
              "skipped": skipped, "parts": scores}
    if a.out is not None:
        a.out.mkdir(parents=True, exist_ok=True)
        (a.out / "ec_bench_report.json").write_text(json.dumps(report, indent=2) + "\n")
    if a.json:
        print(json.dumps(report, indent=2))
    else:
        _print(scores, skipped, usd)
    return 0


def _print_estimate(jobs: list[tuple[dict, Path, dict]], skipped: list[str]) -> float | None:
    """Print each part's estimate; the worst case of them all, or ``None`` for a
    model with no price."""
    for t, _, e in jobs:
        print(f"  {t['mpn']:<10} {e['pages']:2d} pages  typical ${e['usd_typical']}  "
              f"worst ${e['usd_worst']}")
    for line in skipped:
        print(f"  SKIPPED {line}")
    if any(e["usd_worst"] is None for *_, e in jobs):
        print("  no price on file for this model")
        return None
    typical, worst = (sum(e[k] for *_, e in jobs) for k in ("usd_typical", "usd_worst"))
    print(f"  {len(jobs)} parts: typical ${typical:.2f}, worst case ${worst:.2f}")
    return worst


if __name__ == "__main__":
    raise SystemExit(main())
