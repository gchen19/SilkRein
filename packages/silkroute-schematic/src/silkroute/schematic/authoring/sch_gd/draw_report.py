"""SR-1854 — the ``draw`` report ``build_sch`` / ``build_project`` return.

An agent that lays a sheet out through spec ``draw`` entries could not tell from
the build result which of them were honoured: every SR-1810 arm-E agent inferred
declines by diffing ``layer2.engaged`` counts or by probing ``Diagnostics``
directly, and the weakest caller gave up without knowing. The data was always on
the shipped run's ``Diagnostics``; this module turns it into a result block.

Built from the SHIPPED run (``RunResult.diag`` of whatever ``run_on_spec``
returned — the selected candidate when lever selection ran) and the EMITTED
sheet, so a part a post-pose pass moved shows as drift even though its pose
recorded ``posed``. Report-only: nothing here feeds back into the emit.

Per ``draw[i]`` the LAST ``user_pose`` record is authoritative — the SR-1205
override gate declines after emit recorded ``posed``, and the SR-1556 / SR-1821
re-runs record the entry again.
"""
from __future__ import annotations

import re
import statistics
from pathlib import Path

#: Drift below this (mm) is rounding, not a move — the SR-1852 bench's threshold.
DRIFT_TOL_MM = 0.5

_SYM_RE = re.compile(r"^\t\(symbol\b", re.MULTILINE)
_REF_RE = re.compile(r'\(property "Reference" "([^"]+)"')
_AT_RE = re.compile(r"^\t\t\(at ([-\d.]+) ([-\d.]+)", re.MULTILINE)
_UNIT_RE = re.compile(r"^\t\t\(unit (\d+)\)", re.MULTILINE)
_IDX_RE = re.compile(r"^draw\[(\d+)\]$")


def _emitted_positions(sch_path: Path) -> dict[tuple[str, int], tuple[float, float]]:
    """``{(ref, unit): (x, y)}`` for every placed (non-``#``) symbol in an
    emitted sheet. Reads the emitter's own tab-indented layout."""
    text = Path(sch_path).read_text()
    pos: dict = {}
    starts = [m.start() for m in _SYM_RE.finditer(text)]
    for i, s in enumerate(starts):
        block = text[s:starts[i + 1] if i + 1 < len(starts) else len(text)]
        ref, at = _REF_RE.search(block), _AT_RE.search(block)
        if not ref or not at or ref.group(1).startswith("#"):
            continue
        unit = _UNIT_RE.search(block)
        pos[(ref.group(1), int(unit.group(1)) if unit else 1)] = (
            float(at.group(1)), float(at.group(2)))
    return pos


def _ref_key(ref: str) -> tuple[str, int]:
    """``"U1#u2"`` (the per-unit form) → ``("U1", 2)``; ``"C4"`` → ``("C4", 1)``."""
    m = re.match(r"^(.*?)(?:#u(\d+))?$", ref)
    return m.group(1), int(m.group(2)) if m.group(2) else 1


def _entry_shape(entry) -> tuple[str, str | None]:
    """(verb, ref) of a spec ``draw`` entry, for the report row."""
    if not isinstance(entry, dict):
        return "invalid", None
    if "place" in entry:
        return "place", entry.get("place")
    if "anchor" in entry or "chain" in entry:
        anchor = entry.get("anchor")
        return "chain", anchor.split(".")[0] if isinstance(anchor, str) else None
    if "rail" in entry:                                   # #442: a rail names a net
        return "rail", None
    return "invalid", None


def _entries(draw: list, records: list) -> tuple[list, dict]:
    """Per-``draw[i]`` rows (the LAST ``user_pose`` record per entry wins) and the
    ``{ref: held_xy}`` every posed entry placed or adopted.

    SR-2010: a part an entry POSED (``placed`` / ``adopted``) is held where that
    entry put it, whatever another entry recorded as its ``reference``. A
    ``place`` that cannot wait for the chain posing its reference runs first and
    records the reference's PRE-chain spot; merged in list order, that stale
    spot overwrote the chain's hold whenever the place was listed after the
    chain, and the report called an 11 mm "move" on a part nothing had moved."""
    last: dict[int, object] = {}
    for r in records:
        m = _IDX_RE.match(str(r.subject)) if r.component == "user_pose" else None
        if m:
            last[int(m.group(1))] = r
    entries, held, measured_from = [], {}, {}
    for i, entry in enumerate(draw):
        verb, ref = _entry_shape(entry)
        r = last.get(i)
        row = {"index": i, "verb": verb, "ref": ref,
               "decision": r.decision if r is not None else "not_reached",
               "rationale": (r.rationale or "") if r is not None else
               "no decision was recorded for this entry"}
        if r is not None and r.decision == "posed":
            f = r.features or {}
            placed, adopted = f.get("placed", {}) or {}, f.get("adopted", {}) or {}
            row["placed"] = sorted(placed)
            row["adopted"] = sorted(adopted)
            row["claimed"] = sorted(f.get("claimed", []) or [])
            # SR-1858 — present only when it happened, so every other row is unchanged
            if f.get("leader_moved"):
                row["leader_moved"] = f["leader_moved"]
            if f.get("order_bound"):
                row["order_bound"] = f["order_bound"]
            # SR-2150, likewise: an entry withdrawn and run again because an
            # ORDER-BOUND retry (or a re-run) moved a part it had read —
            # ``after`` is that entry's index, ``moved`` the parts.
            if f.get("order_bound_rerun"):
                row["order_bound_rerun"] = f["order_bound_rerun"]
            # SR-1857 — likewise: nets the chain drew part of and ended on a
            # label, and the nets its ``label`` steps put a label on the run of
            # SR-2018 — and the nets it walked a wire along that were NOT drawn
            for k in ("partial", "labelled", "undrawn"):
                if f.get(k):
                    row[k] = sorted(f[k])
            # SR-1855, likewise: ``to`` runs whose knee was moved off a dirty run
            if f.get("knees"):
                row["knees"] = f["knees"]
            for k, (xy, _rot) in {**placed, **adopted}.items():
                held[k] = (float(xy[0]), float(xy[1]))
            # SR-1976: the part the entry is measured from is held too — a move
            # of it after the entry resolved is drift like any other.
            for k, (xy, _rot) in (f.get("reference", {}) or {}).items():
                measured_from[k] = (float(xy[0]), float(xy[1]))
        entries.append(row)
    return entries, {**measured_from, **held}


def draw_held_refs(spec: dict, diag) -> set[str]:
    """Base refs (``"U1#u2"`` → ``"U1"``) the spec's ``draw`` entries HOLD on the
    shipped run: every part an entry placed or adopted, plus the part each entry
    is measured from (a chain's anchor, a ``place``'s ``relative_to``).

    SR-2151: this is the set the edit-preservation lock must yield to. The lock
    pins a part whose file position still matches its ``last_emitted_hash`` to
    the LOCKED position ("a placer retune must not drift a settled layout"), and
    that pin is applied after the pipeline — so on a rebuild into the same
    directory a changed ``place`` or chain was posed where the new spec said and
    then moved back to where the PREVIOUS spec put it, reported as ``drift``.
    A ``draw`` entry in the current spec is the author touching the part through
    the one channel the spec offers; it is newer intent than the lock."""
    draw = spec.get("draw") if isinstance(spec, dict) else None
    if not draw:
        return set()
    records = list(getattr(diag, "records", ()) or ())
    _, held = _entries(draw, records)
    return {_ref_key(k)[0] for k in held}


def _retractions(records: list) -> list:
    """Motifs a pose withdrew, with the causing entry and the nets it cost."""
    out = []
    for r in records:
        if r.component == "templates" and r.rule == "user_pose" \
                and r.decision in ("retracted", "partially_retracted"):
            f = r.features or {}
            out.append({"template": r.subject, "decision": r.decision,
                        "dropped_nets": list(f.get("dropped_nets", [])),
                        "kept_nets": list(f.get("kept_nets", [])),
                        "cause": f.get("cause"),
                        "rationale": r.rationale or ""})
    return out


def _drift(held: dict, sch_path: Path, parts) -> dict:
    """``{ref: mm}`` for held refs off their spot on the emitted sheet.

    The emit translates the whole sheet (centring on the page). Take that shift
    from EVERY part — emitted position vs the run's final ``parts`` — when they
    are given: estimated from the posed refs alone, the shift absorbs the move of
    a lone posed part (one pair ⇒ drift 0 always)."""
    em = _emitted_positions(sch_path)
    pairs = {k: (xy, em[_ref_key(k)]) for k, xy in held.items() if _ref_key(k) in em}
    frame = []
    for k, p in (parts or {}).items():
        at = getattr(p, "at_mm", None)
        if at is not None and _ref_key(str(k)) in em:
            e = em[_ref_key(str(k))]
            frame.append((e[0] - at[0], e[1] - at[1]))
    if not frame:
        frame = [(b[0] - a[0], b[1] - a[1]) for a, b in pairs.values()]
    drift: dict = {}
    if pairs and frame:
        dx = statistics.median(f[0] for f in frame)
        dy = statistics.median(f[1] for f in frame)
        for k, (a, b) in sorted(pairs.items()):
            d = max(abs(b[0] - dx - a[0]), abs(b[1] - dy - a[1]))
            if d > DRIFT_TOL_MM:
                drift[k] = round(d, 2)
    return drift


def _rewritten_wires(records: list) -> list:
    """SR-1855: posed nets a REPAIR pass redrew after the pose drew them — the
    ``posed_wires`` records ``posed_wire_report.report`` leaves on the final
    frame: the ``draw[i]`` that claimed the net, the lost segments and why."""
    return [{"net": r.subject, "draw": (r.features or {}).get("draw"),
             "why": (r.features or {}).get("why", ""),
             "segments": list((r.features or {}).get("segments", []))}
            for r in records
            if r.component == "posed_wires" and r.decision == "rewritten"]


def _pose_anomalies(diag, posed_refs: set) -> list:
    """Fragile Diagnostics records whose subject is a ``draw[i]`` or a posed ref."""
    try:
        fragile = diag.anomalies()
    except Exception:
        fragile = []
    out = [{"component": r.component, "subject": str(r.subject),
            "decision": r.decision, "rationale": r.rationale or ""}
           for r in fragile
           if _IDX_RE.match(str(r.subject)) or str(r.subject) in posed_refs]
    # SR-2150: an entry the runner would re-run behind a mover but has already
    # re-run ``_RERUN_CAP`` times keeps a stale wire/offset — always anomalous.
    out += [{"component": r.component, "subject": str(r.subject),
             "decision": r.decision, "rationale": r.rationale or ""}
            for r in getattr(diag, "records", ()) or ()
            if r.component == "templates" and r.decision == "rerun_capped"]
    return out


def build_draw_report(spec: dict, diag, sch_path=None, parts=None) -> dict | None:
    """The result's ``draw`` block, or ``None`` when the spec has no ``draw``
    entries (so every existing result shape is unchanged).

    Keys:

    * ``entries`` — one row per ``draw[i]``: ``index``, ``verb`` (``place`` /
      ``chain``), ``ref`` (the placed part, or the chain's anchor part),
      ``decision`` (``posed`` / ``declined`` / ``not_reached``), ``rationale``
      and, when posed, the ``placed`` / ``adopted`` / ``claimed`` it reported.
      SR-1858, only when it happened: ``leader_moved`` (a ``place`` whose leader a
      chain or recognizer re-posed: ``leader``, ``from``, ``to``, ``followed``,
      ``note``) and ``order_bound`` (a chain that declined in list order and was
      posed on the second pass; the value is the first decline's reason).
      SR-2150, likewise: ``order_bound_rerun`` (an entry withdrawn and run again
      because the ORDER-BOUND retry of entry ``after`` — or a re-run it caused
      — moved the parts ``moved``, which this entry had wired ``to``, anchored
      on, or been placed relative to; its rationale carries the ``RE-RUN`` note).
      SR-1857, likewise: ``partial`` (nets the chain drew part of and ended on a
      ``label`` — the pins it did not reach connect by name) and ``labelled``
      (nets whose drawn run carries a label a ``label`` step asked for).
      SR-2018, likewise: ``undrawn`` (nets the chain walked a wire along whose run
      was NOT drawn — it neither reached every pin nor ended on ``label``, so
      the router owns the net; the entry's parts are still placed).
    * ``retracted`` — earlier motifs a pose withdrew, wholly or partly:
      ``template``, ``decision``, ``dropped_nets``, ``kept_nets`` and the
      ``cause`` entry index.
    * ``drift`` — posed or adopted refs whose position on the EMITTED sheet is
      more than ``DRIFT_TOL_MM`` off where the pose held them, after the sheet's
      emit translation (taken over every part in ``parts`` — the run's final
      placement — else over the posed refs): ``{ref: mm}``.
      ``None`` only when no emitted sheet was given.
    * ``stretched`` — the SR-1565 span report: nets a ``place`` stretched.
    * ``rewritten_wires`` — SR-1855: posed nets whose drawn wires a repair pass
      redrew (``net``, ``draw``, ``why``, the lost ``segments``). The accepted
      behaviour for a posed run that goes through a body, rides a body edge,
      crosses a foreign pin or rakes a pin stub: reroute it and say so.
    * ``anomalies`` — fragile pose-related decisions (``Diagnostics.anomalies``
      whose subject is a ``draw[i]`` or a posed ref).
    * ``counts`` — totals of each of the above.
    """
    draw = spec.get("draw") if isinstance(spec, dict) else None
    if not draw:
        return None
    records = list(getattr(diag, "records", ()) or ())
    entries, held = _entries(draw, records)
    retracted = _retractions(records)
    drift = (_drift(held, Path(sch_path), parts)
             if sch_path is not None and Path(sch_path).exists() else None)
    stretched = [{"ref": r.subject, "rationale": r.rationale or ""} for r in records
                 if r.component == "user_pose" and r.decision == "stretched"]
    anomalies = _pose_anomalies(diag, set(held))
    rewritten = _rewritten_wires(records)

    return {"entries": entries, "retracted": retracted, "drift": drift,
            "stretched": stretched, "anomalies": anomalies,
            "rewritten_wires": rewritten,
            "counts": _counts(entries, retracted, drift, stretched, anomalies, rewritten)}


def _counts(entries, retracted, drift, stretched, anomalies, rewritten) -> dict:
    """The report's ``counts`` block — one formula for a sheet and for the merge."""
    decided = [e["decision"] for e in entries]
    return {"entries": len(entries),
            "posed": decided.count("posed"),
            "declined": decided.count("declined"),
            "not_reached": decided.count("not_reached"),
            "retracted": sum(x["decision"] == "retracted" for x in retracted),
            "partially_retracted": sum(x["decision"] == "partially_retracted"
                                       for x in retracted),
            "drifted": len(drift) if drift else 0,
            "stretched": len(stretched),
            "anomalies": len(anomalies),
            "rewritten_wires": sum(len(x["segments"]) for x in rewritten)}


def draw_report_warnings(report: dict | None) -> list[str]:
    """One-line warnings for the result's ``warnings`` list — declines, entries
    that never ran, drifted poses and pose anomalies, each naming the entries or
    refs. Empty when everything posed and held."""
    if not report:
        return []
    out: list[str] = []
    c = report["counts"]
    bad = [e for e in report["entries"] if e["decision"] != "posed"]
    if bad:
        first = "; ".join(f"draw[{e['index']}] {e['decision']}: {e['rationale'][:160]}"
                          for e in bad[:3])
        out.append(f"draw: {len(bad)} of {c['entries']} entries not honoured — {first}"
                   + (" …" if len(bad) > 3 else "")
                   + " (see result['draw']['entries'])")
    left = [e for e in report["entries"]
            if e.get("leader_moved") and not e["leader_moved"].get("followed")]
    if left:
        out.append(f"draw: {len(left)} placement(s) did not follow a leader that moved — "
                   + "; ".join(f"draw[{e['index']}]: {e['leader_moved']['note'][:200]}"
                               for e in left[:3])
                   + (" …" if len(left) > 3 else ""))
    dropped = [e for e in report["entries"] if e.get("undrawn")]
    if dropped:
        out.append(f"draw: {len(dropped)} posed entr{'y' if len(dropped) == 1 else 'ies'} "
                   "drew no wire of a net the chain ran along (it did not reach every "
                   "pin of the net and did not end on 'label') — "
                   + "; ".join(f"draw[{e['index']}]: {', '.join(e['undrawn'])}"
                               for e in dropped[:3])
                   + (" …" if len(dropped) > 3 else "")
                   + " (see result['draw']['entries'][i]['undrawn'])")
    if report["drift"]:
        worst = sorted(report["drift"].items(), key=lambda kv: -kv[1])[:5]
        out.append(f"draw: {len(report['drift'])} posed part(s) moved after posing, "
                   f"worst {', '.join(f'{k} {v} mm' for k, v in worst)} "
                   "(see result['draw']['drift'])")
    if report["anomalies"]:
        out.append(f"draw: {len(report['anomalies'])} pose anomal"
                   f"{'y' if len(report['anomalies']) == 1 else 'ies'} — "
                   + "; ".join(f"{a['subject']}: {a['rationale'][:120]}"
                               for a in report["anomalies"][:3])
                   + " (see result['draw']['anomalies'])")
    return out


# --- SR-2432: a hierarchical build resolves each entry on ONE sheet -------------

_CHAIN_PART_KEYS = ("series", "shunt_down", "shunt_up")
_IDX_IN_TEXT_RE = re.compile(r"draw\[(\d+)\]")


def _pin_ref(token) -> str | None:
    """``"U1.6"`` / ``"U1#u2.7"`` → ``"U1"``; anything else → ``None``."""
    if not isinstance(token, str) or "." not in token:
        return None
    return _ref_key(token.rsplit(".", 1)[0].strip())[0] or None


def _chain_refs(steps, out: list) -> None:
    for step in steps if isinstance(steps, (list, tuple)) else ():
        if not isinstance(step, dict):
            continue
        out.extend(_ref_key(step[key])[0] for key in _CHAIN_PART_KEYS
                   if isinstance(step.get(key), str))
        if "to" in step and _pin_ref(step["to"]):
            out.append(_pin_ref(step["to"]))
        if isinstance(step.get("branch"), (list, tuple)):
            for sub in step["branch"]:
                _chain_refs(sub, out)


def draw_entry_refs(entry) -> list[str]:
    """Every part a spec ``draw`` entry names, as base refs (``"U1#u2"`` →
    ``"U1"``), the part it poses / hangs off first: a ``place``'s ``place``,
    ``relative_to`` (not ``"sheet"``) and both ``align`` pins; a chain's
    ``anchor`` part, every ``series`` / ``shunt_*`` part, every ``to`` pin and
    the same through ``branch``. Unknown and malformed tokens are skipped —
    the sheet's own run declines those by name. Order-preserving, deduplicated."""
    if not isinstance(entry, dict):
        return []
    found: list = []
    if "place" in entry:
        if isinstance(entry.get("place"), str):
            found.append(_ref_key(entry["place"])[0])
        rel = entry.get("relative_to")
        if isinstance(rel, str) and rel != "sheet":
            found.append(_ref_key(rel)[0])
        align = entry.get("align")
        if isinstance(align, str) and align.startswith("pin:") and "=" in align:
            found += [r for r in map(_pin_ref, align[4:].split("=", 1)) if r]
    else:
        if _pin_ref(entry.get("anchor")):
            found.append(_pin_ref(entry.get("anchor")))
        _chain_refs(entry.get("chain"), found)
    out: list[str] = []
    for r in found:
        if r and r not in out:
            out.append(r)
    return out


def _remap_text(text, indices: list[int]):
    """``draw[k]`` in a sheet-local rationale → the spec's own index."""
    if not isinstance(text, str):
        return text
    return _IDX_IN_TEXT_RE.sub(
        lambda m: f"draw[{indices[int(m.group(1))]}]"
        if int(m.group(1)) < len(indices) else m.group(0), text)


def _remap_row(row: dict, indices: list[int], sheet: str) -> dict:
    """A per-sheet report row re-indexed into the spec's ``draw`` list and
    tagged with its ``sheet``. Indices live in ``index`` / ``cause`` / ``draw``
    (ints), ``order_bound_rerun.after``, and as ``draw[k]`` inside the text
    fields and anomaly subjects."""
    out = dict(row)
    for key in ("index", "cause", "draw"):
        if isinstance(out.get(key), int) and out[key] < len(indices):
            out[key] = indices[out[key]]
    for key in ("rationale", "order_bound", "why", "subject", "note"):
        if key in out:
            out[key] = _remap_text(out[key], indices)
    if isinstance(out.get("leader_moved"), dict):
        out["leader_moved"] = {**out["leader_moved"],
                               "note": _remap_text(out["leader_moved"].get("note"), indices)}
    if isinstance(out.get("order_bound_rerun"), dict):
        after = out["order_bound_rerun"].get("after")
        if isinstance(after, int) and after < len(indices):
            out["order_bound_rerun"] = {**out["order_bound_rerun"], "after": indices[after]}
    out["sheet"] = sheet
    return out


def merge_sheet_draw_reports(sheets: list[tuple[str, list[int], dict | None]],
                             declined: list[dict]) -> dict:
    """SR-2432: the ``draw`` block of a hierarchical build — the per-sheet reports
    (``(sheet_name, spec_indices, report)``; ``spec_indices[k]`` is the spec's
    index of that sheet's ``draw[k]``) re-indexed into the spec's own list and
    tagged with ``sheet``, plus the entries the hierarchy ``declined`` before any
    sheet ran (an entry whose parts span sheets). Same keys and ``counts`` as
    :func:`build_draw_report`; ``drift`` is the union over sheets (a ref lives on
    one sheet). ``entries`` are in spec order, so :func:`draw_report_warnings`
    reads the merge exactly as it reads one sheet."""
    entries, retracted, stretched, anomalies, rewritten = list(declined), [], [], [], []
    drift: dict = {}
    measured = False
    for sheet, indices, rep in sheets:
        if not rep:
            continue
        entries += [_remap_row(e, indices, sheet) for e in rep["entries"]]
        retracted += [_remap_row(x, indices, sheet) for x in rep["retracted"]]
        stretched += [_remap_row(x, indices, sheet) for x in rep["stretched"]]
        anomalies += [_remap_row(x, indices, sheet) for x in rep["anomalies"]]
        rewritten += [_remap_row(x, indices, sheet) for x in rep["rewritten_wires"]]
        if rep["drift"] is not None:
            measured = True
            drift.update(rep["drift"])
    entries.sort(key=lambda e: e.get("index", -1))
    drift_out = drift if measured else None
    return {"entries": entries, "retracted": retracted, "drift": drift_out,
            "stretched": stretched, "anomalies": anomalies,
            "rewritten_wires": rewritten,
            "counts": _counts(entries, retracted, drift_out, stretched, anomalies, rewritten)}
