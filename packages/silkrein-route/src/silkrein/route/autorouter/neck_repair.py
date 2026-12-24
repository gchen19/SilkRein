"""Widen the sub-minimum tracks Freerouting's fanout stage necks to (SR-2332).

Freerouting 2.3+ runs an SMD fanout stage before the main autorouter (on by
default; SR-2117 kept it on because turning it off cost 22 open connections over
the 10-board bench). When the fanout stage cannot insert a pin's escape at the
class width it falls back to ``FoundConnectionInserter.insertFanoutMicroNeckdown``,
which tries half-widths of **3/4, 3/5 and 1/2 of the class half-width** (plus the
pin's own neck-down width when it is narrower). That fallback is gated on
``ctrl.isFanout || ctrl.withNeckdown`` — so ``--router.automatic_neckdown=false``
does not turn it off — and it reads neither ``router.neck_width_um`` nor any
minimum width. With the class width at the board's minimum, every candidate is
below the minimum: 3/4 of 0.2 mm is the 0.15 mm that solar_charger came back with
(31 ``track_width`` errors on 2.5.0; 2.2.4 has no fanout stage and none).
Disassembled from the 2.5.0 jar; see ``design/router_bench/2026-10-31-2332-fr250-neck.md``.

There is no setting that floors the fallback, so the repair is after the fact:
:func:`widen_sub_min_tracks` sets every routed track narrower than the board's
``min_track_width`` back to that width, and :func:`repair_sub_min_tracks` keeps
the widening only where KiCad's own DRC, on a refilled copy, says it adds no
error. A track whose widened copy is named by a new error goes back to the width
the router gave it (it then still reads as ``track_width``, which is the truth).
The FR neck is a router artefact more often than a geometric need: the
fallback fires on any failed full-width insertion at FR's own clearance (the
board rule plus our ``clearance_margin_um``), and on solar_charger all 31 widen
with no new DRC error.

Copper that was on the input board is never touched (it is the user's), and
neither is locked copper.

SR-2721: the same fallback necks an impedance class to 3/4 of ITS width (USB_D+
0.266 -> 0.1994 mm, RF_FEED 0.35 -> 0.2624 mm), which is above the board minimum
and so invisible to the floor above. Those widths are ``.kicad_dru`` rules
(``z50_<net>`` / ``zdiff<Z>_<class>``), whose conditions are KiCad expressions, so
the floor for them is read off KiCad's own DRC instead of re-implemented: with
``rule_widths=True`` every router segment the baseline report names in a
``track_width`` error is widened to the ``min width`` that error states
(:func:`rule_width_targets`), under the same adopt-only-if-no-new-error rule.
"""
from __future__ import annotations

import re
import shutil
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from .edge_nudge import _copper_items, input_copper_uuids

_WIDTH = re.compile(r"\(width\s+([-\d.eE+]+)\)")
#: Half of KiCad's 0.1 µm width step: float noise only. A track one step under the rule
#: (0.0888 mm on a 0.0889 mm minimum, #456) is a ``track_width`` DRC error.
_TOL_MM = 5e-5
#: DRC types that are the necks themselves, or that only a widening can clear.
_SELF = ("track_width",)
#: kicad-cli's ``track_width`` text: "... min width 0.3500 mm; actual 0.2624 mm".
_MIN_WIDTH = re.compile(r"min width\s+([\d.]+)\s*mm")
#: A ``.kicad_dru`` that floors some track width (SR-2721) — worth a DRC to read.
_DRU_WIDTH_MIN = re.compile(r"\(constraint\s+track_width\b[^)]*\(min\s")


def _fmt(v: float) -> str:
    s = f"{v:.6f}".rstrip("0").rstrip(".")
    return s or "0"


def sub_min_tracks(routed_text: str, input_text: str, min_track_mm: float) -> list[dict]:
    """The routed board's own (not input, not locked) ``segment`` blocks narrower
    than ``min_track_mm``: ``[{uuid, span, width}]``."""
    mine = input_copper_uuids(routed_text, input_text)
    out = []
    for it in _copper_items(routed_text):
        a, b = it["span"]
        body = routed_text[a:b]
        if not body.lstrip().startswith("(segment") or it["locked"]:
            continue
        if not it["uuid"] or it["uuid"] in mine:
            continue
        w = 2.0 * it["half"]
        if w < min_track_mm - _TOL_MM:
            out.append({"uuid": it["uuid"], "span": (a, b), "width": round(w, 6),
                        "target": min_track_mm})
    return out


def dru_floors_track_width(pcb: Path | str) -> bool:
    """Whether ``pcb``'s ``.kicad_dru`` carries a ``track_width`` ``min`` rule."""
    try:
        return bool(_DRU_WIDTH_MIN.search(Path(pcb).with_suffix(".kicad_dru").read_text()))
    except OSError:
        return False


def rule_width_targets(report: dict, routed_text: str, input_text: str) -> list[dict]:
    """The router's own segments a DRC ``report`` names in a ``track_width``
    error, each with ``target`` = the ``min width`` that error states (SR-2721).
    Same shape as :func:`sub_min_tracks`; the user's and locked copper are skipped."""
    want: dict[str, float] = {}
    for v in _errors(report):
        m = _MIN_WIDTH.search(str(v.get("description", "")))
        if v.get("type") != "track_width" or not m:
            continue
        for it in v.get("items") or []:
            if it.get("uuid"):
                want[it["uuid"]] = max(want.get(it["uuid"], 0.0), float(m.group(1)))
    if not want:
        return []
    found = sub_min_tracks(routed_text, input_text, max(want.values()) + 1.0)
    return [dict(t, target=want[t["uuid"]]) for t in found
            if t["uuid"] in want and t["width"] < want[t["uuid"]] - _TOL_MM]


def _merge_targets(a: list[dict], b: list[dict]) -> list[dict]:
    """``a`` + ``b`` by uuid, keeping the wider target."""
    out = {t["uuid"]: t for t in a}
    for t in b:
        if t["uuid"] not in out or t["target"] > out[t["uuid"]]["target"]:
            out[t["uuid"]] = t
    return sorted(out.values(), key=lambda t: t["span"][0])


def widen_sub_min_tracks(text: str, tracks: list[dict], min_track_mm: float,
                         only: set[str] | None = None) -> str:
    """``text`` with each of ``tracks`` (restricted to ``only`` uuids when given)
    rewritten at its own ``target`` width, else ``min_track_mm``. Spans must
    come from ``text``."""
    out, last = [], 0
    for t in sorted(tracks, key=lambda t: t["span"][0]):
        if only is not None and t["uuid"] not in only:
            continue
        a, b = t["span"]
        out.append(text[last:a])
        w = t.get("target", min_track_mm)
        out.append(_WIDTH.sub(f"(width {_fmt(w)})", text[a:b], count=1))
        last = b
    out.append(text[last:])
    return "".join(out)


def _errors(report: dict) -> list[dict]:
    from .route_verdict import is_routing_error  # #186: pad-only mask bridges are warnings
    return [v for v in (report.get("violations") or []) if is_routing_error(v)]


def _by_type(report: dict) -> Counter:
    return Counter(v.get("type") for v in _errors(report) if v.get("type") not in _SELF)


def _named(report: dict, uuids: set[str]) -> set[str]:
    """Which of ``uuids`` a non-self DRC error names."""
    hit: set[str] = set()
    for v in _errors(report):
        if v.get("type") in _SELF:
            continue
        for it in v.get("items") or []:
            if it.get("uuid") in uuids:
                hit.add(it["uuid"])
    return hit


def _stage_probe(routed: Path, workdir: Path) -> Path:
    probe = workdir / (routed.stem + ".neckprobe.kicad_pcb")
    for ext in (".kicad_pro", ".kicad_dru"):
        side = routed.with_suffix(ext)
        if side.exists():
            shutil.copy(side, probe.with_suffix(ext))
    shutil.copy(routed, probe)
    return probe


def repair_sub_min_tracks(pcb_in: Path | str, routed: Path | str, min_track_mm: float,
                          grade: Callable[[Path], dict], workdir: Path | str,
                          max_rounds: int = 3, rule_widths: bool = False) -> dict:
    """Widen ``routed``'s sub-minimum router tracks in place where DRC allows.

    ``grade(board) -> kicad-cli DRC report`` must grade a refilled COPY of the
    board it is handed against the input's rules (the orchestrator's grader).
    The board as routed is graded once as the baseline; a candidate is adopted
    only when it has, per error type (``track_width`` aside), no more errors than
    the baseline. Each round, widened tracks a non-``track_width`` error names go
    back to their routed width. Returns ``{found, widened, kept_narrow,
    min_track_mm, rounds, adopted}`` (``kept_narrow``: uuids left at the router's
    width because widening them added an error). ``rule_widths`` (SR-2721) also
    widens every router segment the baseline names in a ``track_width`` error to
    that error's ``min width`` (a ``.kicad_dru`` class rule); the result then
    carries ``rule_width_found``.
    """
    routed = Path(routed)
    text, given = routed.read_text(), Path(pcb_in).read_text()
    tracks = sub_min_tracks(text, given, min_track_mm)
    info: dict = {"found": len(tracks), "widened": 0, "kept_narrow": [],
                  "min_track_mm": min_track_mm, "rounds": 0, "adopted": False}
    if not tracks and not rule_widths:
        return info
    probe = _stage_probe(routed, Path(workdir))
    base_report = grade(probe)
    if base_report is None:              # no baseline to hold a widening to (#683)
        return {**info, "reason": "the DRC of the routed board gave no report"}
    if rule_widths:
        ruled = rule_width_targets(base_report, text, given)
        info["rule_width_found"] = len(ruled)
        tracks = _merge_targets(tracks, ruled)
        info["found"] = len(tracks)
    if not tracks:
        return info
    info["widths_found"] = sorted({t["width"] for t in tracks})
    return _adopt_widening(info, tracks, text, routed, probe, _by_type(base_report),
                           grade, min_track_mm, max_rounds)


def _adopt_widening(info: dict, tracks: list[dict], text: str, routed: Path, probe: Path,
                    base: Counter, grade: Callable[[Path], dict], min_track_mm: float,
                    max_rounds: int) -> dict:
    """The adopt loop of :func:`repair_sub_min_tracks`."""
    keep = {t["uuid"] for t in tracks}
    for rnd in range(1, max_rounds + 1):
        info["rounds"] = rnd
        cand = widen_sub_min_tracks(text, tracks, min_track_mm, only=keep)
        probe.write_text(cand)
        rep = grade(probe)
        if rep is None:
            info["reason"] = "the DRC of the widened board gave no report"
            break
        added = {k: n - base.get(k, 0) for k, n in _by_type(rep).items()
                 if n > base.get(k, 0)}
        if not added:
            routed.write_text(cand)
            info.update(widened=len(keep), adopted=True,
                        kept_narrow=sorted({t["uuid"] for t in tracks} - keep))
            return info
        info.setdefault("added_by_round", []).append(added)
        blamed = _named(rep, keep)
        if not blamed:            # an error no widened track is named in: stop
            break
        keep -= blamed
        if not keep:
            break
    info["kept_narrow"] = sorted(t["uuid"] for t in tracks)
    return info
