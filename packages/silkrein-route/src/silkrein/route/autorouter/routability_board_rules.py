"""Board design-rule auto-read: netclass, diff-pair gap, hole rules, project-file staging and the
.kicad_pro writeback guard.

Split out of :mod:`routability` (SR-1686); re-exported there.
"""
from __future__ import annotations

import contextlib
import json
import re
import shutil
from pathlib import Path
from typing import Optional

# --- KRT's post-route .kicad_pro writeback (SR-1108) --------------------------
#
# Every KRT routing front-end (``route.py`` / ``route_diff.py`` /
# ``route_planes.py`` / ``route_disconnected_planes.py``) ends its run with
# ``fix_kicad_drc_settings.fix_project_for_output``: it lowers the OUTPUT
# board's sibling ``.kicad_pro`` constraint floors and net classes to whatever
# the run actually laid, and demotes eight DRC categories to ``ignore``. From
# KRT's own point of view that is reasonable — it stops stock-default noise on
# copper the router legitimately placed at the fab floor. From ours it is rule
# laundering, because that project file IS the grading floor our DRC delta is
# measured against, and it is the file the caller ships next to the board.
#
# Measured (SR-1108, KRT v0.18.2):
#   * ``solar_charger`` — the board's own project rewritten in place:
#     ``min_hole_clearance`` 0.19 -> 0.1 mm and SEVEN severities flipped,
#     four of them ``error`` -> ``ignore`` (annular_width, courtyards_overlap,
#     malformed_courtyard, lib_footprint_mismatch) plus
#     ``starved_thermal`` ``error`` -> ``warning``. The routed board then DRCs
#     33 violations / 1 error; against its OWN rules it is 134 / 9.
#   * the T8 ``boxed_pad`` toy — Default net class clearance 0.2 -> 0.1818,
#     via 0.6/0.3 -> 0.25/0.15, so a via three sizes below the board's rule
#     grades clean: 1 violation shipped vs 4 against the board's rules.
#
# ``fanout_then_krt`` is the sharpest edge: it stages the user's real
# ``.kicad_pro`` AT the routing output path and hands the pair back as the
# deliverable, so KRT rewrites the caller's own file in place with nothing
# downstream to undo it. The other wrappers only escape by re-copying the
# input's sidecars afterwards — an ordering accident, not a contract.
#
# So the contract is enforced here, at the one place every KRT run passes
# through, in two layers (the shape SR-1088 used for the rescue itself):
#   1. ``--no-fix-drc-settings`` when the resolved checkout speaks it, so the
#      degraded bytes are never written; and
#   2. :func:`_restore_project_rules`, which puts the file back anyway — a KRT
#      too old for the flag (v0.15.11 has no ``fix_kicad_drc_settings.py`` at
#      all, and an unknown flag is an argparse hard error, so it cannot simply
#      be passed unconditionally) or one that ignores it still cannot degrade
#      the caller's rules.


def _snapshot_project_rules(pcb_out: Path) -> bytes | None:
    """The output board's sibling ``.kicad_pro`` bytes, or None if absent.

    ``.kicad_pro`` resolution matches KRT's own ``find_project`` (stem +
    ``.kicad_pro``), so the file snapshotted here is exactly the one its
    writeback would target."""
    try:
        return Path(pcb_out).with_suffix(".kicad_pro").read_bytes()
    except OSError:
        return None


def _restore_project_rules(pcb_in: Path, pcb_out: Path,
                           before: bytes | None) -> bool:
    """Undo any KRT writeback to ``pcb_out``'s ``.kicad_pro`` (SR-1108).

    Three cases, all of which leave the caller holding rules it wrote:

    * the file was already there (the caller staged its real project beside
      the output, as ``fanout_then_krt`` does) — restore its exact bytes;
    * it was not, and the INPUT board has one — copy the input's across
      verbatim, so the routed board still ships with the rules it was routed
      against, just not the lowered ones;
    * neither had one — KRT seeded a minimal project of its own invention;
      remove it, which is the honest pre-state (no project ⇒ KiCad defaults).

    Returns True iff something had to be undone — the caller reports that, so
    a KRT that ignores ``--no-fix-drc-settings`` is visible rather than silent.
    """
    out_pro = Path(pcb_out).with_suffix(".kicad_pro")
    in_pro = Path(pcb_in).with_suffix(".kicad_pro")
    try:
        now: bytes | None = out_pro.read_bytes()
    except OSError:
        now = None
    if now == before:
        return False
    if before is not None:
        out_pro.write_bytes(before)
    elif in_pro.exists() and in_pro.resolve() != out_pro.resolve():
        shutil.copy(in_pro, out_pro)
    else:
        with contextlib.suppress(OSError):
            out_pro.unlink()
    return True


# --- board design-rule auto-read --------------------------------------------


# KiCad's built-in Default-netclass diff-pair gap — what DRC's
# diff_pair_gap_out_of_range grades against when the project defines no
# explicit rule (kicad-cli applies it even with no .kicad_pro at all).
_KICAD_DEFAULT_DIFF_PAIR_GAP = 0.25
# Auto-gap headroom above the DRC bound: KRT's chamfered coupled run
# quantizes up to ~10 µm under the requested gap (see route_diff_pairs).
_DIFF_PAIR_GAP_MARGIN_MM = 0.01


def _board_diff_pair_rules(
        pcb_path: Path | str) -> tuple[Optional[float], Optional[float]]:
    """Read the Default-netclass ``diff_pair_gap``/``diff_pair_width`` (mm)
    from the board's sibling ``.kicad_pro`` — same discovery + defensive
    contract as :func:`_board_netclass_rules`; ``(None, None)`` when absent."""
    cls = _default_netclass(pcb_path)
    if cls is None:
        return (None, None)
    g = cls.get("diff_pair_gap")
    w = cls.get("diff_pair_width")
    return (float(g) if isinstance(g, (int, float)) else None,
            float(w) if isinstance(w, (int, float)) else None)


def _default_netclass(pcb_path: Path | str) -> Optional[dict]:
    """The Default netclass dict from the sibling ``.kicad_pro``, else None."""
    pcb_path = Path(pcb_path)
    pro = pcb_path.with_suffix(".kicad_pro")
    if not pro.exists():
        siblings = sorted(pcb_path.parent.glob("*.kicad_pro")) \
            if pcb_path.parent.exists() else []
        if len(siblings) != 1:
            return None
        pro = siblings[0]
    try:
        data = json.loads(pro.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    classes = (data.get("net_settings") or {}).get("classes")
    if not isinstance(classes, list):
        return None
    for cls in classes:
        if isinstance(cls, dict) and cls.get("name") == "Default":
            return cls
    return None


def _stage_project_file(pcb_in: Path, pcb_out: Path) -> None:
    """Put the input's sibling ``.kicad_pro`` beside the output when the
    output has none (SR-1450). KRT ≥ 0.22 reads every net class and the
    ``rules.min_*`` floors from the OUTPUT's sibling project (its
    ``find_project`` is stem-based), and the refill needs the same file —
    without it the run routes at KRT's built-in defaults and kicad-cli
    refills against KiCad's, both silently.

    The sibling ``.kicad_dru`` is staged the same way (SR-2860): KRT's design-rule
    resolver reads it from beside the output too, and without it a per-net
    ``track_width`` rule (an impedance net's ``z50_<net>``) is invisible to
    the route, so KRT necks that net to the Default width."""
    for ext in (".kicad_pro", ".kicad_dru"):
        src = Path(pcb_in).with_suffix(ext)
        dst = Path(pcb_out).with_suffix(ext)
        if src.is_file() and not dst.exists() and src.resolve() != dst.resolve():
            shutil.copy(src, dst)



def _has_zones(pcb: Path) -> bool:
    """Cheap: a board with no ``(zone`` has nothing to refill."""
    try:
        return "(zone" in Path(pcb).read_text(errors="replace")
    except OSError:
        return False


def _refill_zones(pcb: Path) -> bool | None:
    """Refill ``pcb``'s zones in place with kicad-cli; ``None`` when no
    kicad-cli is available (reported, never raised)."""
    return _refill_zones_checked(pcb)[0]


def _refill_zones_checked(pcb: Path, *, baseline: Path | None = None,
                          into: dict | None = None) -> tuple[bool, list]:
    """:func:`_refill_zones` plus the vias the refill RE-NETTED (SR-1753). This is
    the first refill a KRT board gets, so it is the one that can do the damage
    (a stale fill in the input turns vias into the pour's net). A later grader
    refill sees an already-renetted board and reports nothing. With ``baseline``
    the zones the route did not touch keep its fill (SR-2718), reported in
    ``into["fill_transplant"]``."""
    try:
        from silkrein.core.cli import KiCadCli
        from silkrein.core.zone_fill_transplant import refill_keeping_fills
        res, tr = refill_keeping_fills(KiCadCli(), Path(pcb), baseline=baseline,
                                       rules_from=Path(pcb))
    except Exception:
        return False, []
    if tr is not None and into is not None:
        into["fill_transplant"] = tr
    return True, list(getattr(res, "renetted_vias", None) or [])


#: KiCad's Board Setup defaults when a project does not set them.
_KICAD_DEFAULT_HOLE_CLEARANCE_MM = 0.25
_KICAD_DEFAULT_VIA_MM = (0.6, 0.3)


def board_hole_rules(pcb_path: Path | str) -> dict:
    """What KiCad's ``hole_clearance`` check will demand of a router (SR-1455).

    KiCad measures copper → **hole edge** (Board Setup "hole clearance",
    ``rules.min_hole_clearance``, default 0.25 mm). KRT 0.22
    holds that board-wide value at NPTH holes and models copper → **copper**
    only at plated ones (0.25.0 also holds a new via's hole off other nets' pads, but
    not off their tracks: measured, #908), so a via whose annular ring is thinner than
    ``hole_clearance − clearance`` can sit at exactly the class clearance from a
    pad or track and still fail KiCad by ``hole_clearance − annular − clearance``
    (measured: 0.235 / 0.245 mm actuals against 0.25 on tps61235, 16 grazes on
    adp5052 — every one under ``--escalation board``). KRT's own ``.kicad_pro``
    writeback sets ``min_hole_clearance`` **to its copper clearance**, which is
    the model gap stated in its own hand.

    Returns ``{hole_clearance, clearance, via_size, via_drill, annular,
    min_annular, needed_clearance}`` in mm:

    * ``annular`` — the Default class via's ring, ``(via_size − via_drill) / 2``;
    * ``min_annular`` — the board's ``min_via_annular_width`` floor, which is
      the thinnest ring KRT may clamp a via-in-pad down to under ``board``
      escalation (its ``design_rules.narrowed`` names those);
    * ``needed_clearance`` — ``max(clearance, hole_clearance − min_annular)``:
      the copper clearance that makes KRT's copper-only standoff cover KiCad's
      hole rule for every via KRT is allowed to lay.

    Never raises; a missing project falls back to KiCad's defaults.
    """
    pro = Path(pcb_path).with_suffix(".kicad_pro")
    rules: dict = {}
    classes: list = []
    try:
        data = json.loads(pro.read_text(encoding="utf-8-sig"))
        rules = (data.get("board", {}).get("design_settings", {}).get("rules", {}) or {})
        classes = data.get("net_settings", {}).get("classes", []) or []
    except (OSError, json.JSONDecodeError, AttributeError):
        pass
    default = next((c for c in classes if c.get("name") == "Default"),
                   classes[0] if classes else {})

    def _f(v, fallback):
        return float(v) if isinstance(v, (int, float)) else fallback

    hole_clearance = _f(rules.get("min_hole_clearance"), _KICAD_DEFAULT_HOLE_CLEARANCE_MM)
    via_size = _f(default.get("via_diameter"), _KICAD_DEFAULT_VIA_MM[0])
    via_drill = _f(default.get("via_drill"), _KICAD_DEFAULT_VIA_MM[1])
    clearance = _f(default.get("clearance"), 0.2)
    annular = round((via_size - via_drill) / 2, 4)
    min_annular = _f(rules.get("min_via_annular_width"), annular)
    min_annular = min(min_annular, annular)
    needed = round(max(clearance, hole_clearance - min_annular), 4)
    return {"hole_clearance": hole_clearance, "clearance": clearance,
            "via_size": via_size, "via_drill": via_drill, "annular": annular,
            "min_annular": min_annular, "needed_clearance": needed}


def _board_net_names(pcb_path: Path | str) -> list[str]:
    """Every named net on the board — KiCad 9 ``(net N "name")`` declarations
    and KiCad 10 per-item ``(net "name")`` references both count."""
    try:
        txt = Path(pcb_path).read_text(errors="replace")
    except OSError:
        return []
    names = (set(re.findall(r'\(net \d+ "([^"]*)"\)', txt))
             | set(re.findall(r'\(net "([^"]*)"\)', txt)))
    return sorted(n for n in names if n)


def hole_clearance_guard(pcb_in: Path | str, workdir: Path, *, grid_step: float,
                         class_clearance: float | None) -> dict:
    """SR-1455: the copper standoff that makes KRT's copper-only model honour
    KiCad's copper-to-hole rule, as a per-net clearance file.

    KRT 0.22 applies ``min_hole_clearance`` to NPTH walls only (0.25.0 also between a
    via and other nets' pads, so the guard is left to do the tracks, #908), and its
    via-in-pad clamp lays 0.45/0.3 vias (0.075 ring) below the board's own
    ring floor — so at exact class clearance a via drill sits
    ``hole_clearance − ring − clearance`` inside KiCad's rule. Every knob was
    measured (2026-09-06, tps61235 / adp5052 / tps65263, ``--escalation
    board``): the margin multiplier is inert, a declared ``min_hole_clearance``
    is inert, a raised ring floor is inert, a wider Default ``--clearance`` is
    non-monotonic because non-Default classes keep theirs. **A per-net map
    (``--net-clearances``) at ``needed + grid_step`` = 0.225 mm removed every
    graze (3 → 0, 16 → 0, 4 → 0) and improved the M5 key on all three
    (3 → 1, 19 → 6, 10 → 6)** — at a cost in open nets (+1, +3, 0). On the
    boards that had no grazes it is a cost only: bq25622 1 → 4 open nets (the
    board KRT beats Freerouting on), tps546c23 7 → 6 on the key, lmr33630 and
    max38641 unchanged. So it ships **opt-in** (``options["hole_clearance_guard"]
    = True``); :func:`hole_clearance_risk` is always on the result and names
    the vias that make it worth switching on for a given board. Since #1018 a run without
    the guard has the board's hole clearance as a rule instead (:mod:`.krt_hole_rule`), which
    leaves fewer nets open on most boards; two ball-grid boards close only with the guard.

    Returns ``{needed, applied, clearance_file, nets, ...board_hole_rules}``;
    ``applied`` False (and no file) when the board's classes already cover the
    rule."""
    rules = board_hole_rules(pcb_in)
    needed = round(rules["needed_clearance"] + grid_step, 4)
    base = class_clearance if class_clearance is not None else rules["clearance"]
    out = {**rules, "needed": needed, "grid_step": grid_step, "applied": False,
           "clearance_file": None, "nets": 0}
    if needed <= base + 1e-9:
        return out
    nets = _board_net_names(pcb_in)
    if not nets:
        return out
    path = Path(workdir) / "hole_clearance_guard.net_clearances.json"
    path.write_text(json.dumps(dict.fromkeys(nets, needed)))
    out.update(applied=True, clearance_file=str(path), nets=len(nets))
    return out


def hole_clearance_risk(pcb_routed: Path | str, pcb_rules: Path | str | None = None) -> dict:
    """SR-1455: which vias on the ROUTED board KiCad's hole rule will bite.

    KRT keeps copper-to-copper clearance; KiCad wants copper-to-hole-edge
    (``hole_clearance``, 0.25 mm default). A via with ring ``a`` therefore
    needs ``clearance ≥ hole_clearance − a`` from foreign copper; every via
    whose ring is thinner than ``hole_clearance − class clearance`` is one KRT
    may have parked exactly at class clearance and KiCad will flag. Measured
    2026-09-06: every ``hole_clearance`` graze on four boards was a 0.45/0.3
    via (0.075 ring) that KRT's via-in-pad clamp laid — and no KRT knob
    (``--routing-clearance-margin``, a declared ``min_hole_clearance``, a raised
    ``min_via_annular_width`` floor, a wider ``--clearance``) removed them
    reliably. So the honest deliverable is to NAME them beside the result.

    Returns ``{hole_clearance, clearance, ring_needed, vias_total,
    vias_at_risk, at_risk: [{x, y, size, drill, ring, net}] (≤ 20)}``."""
    import re as _re
    rules = board_hole_rules(pcb_rules or pcb_routed)
    ring_needed = round(rules["hole_clearance"] - rules["clearance"], 4)
    try:
        txt = Path(pcb_routed).read_text(errors="replace")
    except OSError:
        return {"hole_clearance": rules["hole_clearance"], "clearance": rules["clearance"],
                "ring_needed": ring_needed, "vias_total": 0, "vias_at_risk": 0, "at_risk": [],
                "unreadable": str(pcb_routed)}
    at_risk: list[dict] = []
    total = 0
    for blk in _re.findall(r"\(via\n(.*?)\n\t\)", txt, _re.DOTALL):
        at = _re.search(r"\(at ([-\d.]+) ([-\d.]+)\)", blk)
        sz = _re.search(r"\(size ([\d.]+)\)", blk)
        dr = _re.search(r"\(drill ([\d.]+)\)", blk)
        if not (at and sz and dr):
            continue
        total += 1
        ring = round((float(sz.group(1)) - float(dr.group(1))) / 2, 4)
        if ring < ring_needed - 1e-6:
            net = _re.search(r'\(net "([^"]*)"\)', blk) or _re.search(r"\(net (\d+)\)", blk)
            at_risk.append({"x": float(at.group(1)), "y": float(at.group(2)),
                            "size": float(sz.group(1)), "drill": float(dr.group(1)),
                            "ring": ring, "net": net.group(1) if net else None})
    return {"hole_clearance": rules["hole_clearance"], "clearance": rules["clearance"],
            "ring_needed": ring_needed, "vias_total": total,
            "vias_at_risk": len(at_risk), "at_risk": at_risk[:20]}


def _board_netclass_rules(
        pcb_path: Path | str) -> tuple[Optional[float], Optional[float]]:
    """Read the board's Default-netclass clearance/track-width from its
    sibling ``.kicad_pro``.

    KiCad stores the project's net classes as JSON under
    ``net_settings -> classes`` (a list); the entry with ``name == "Default"``
    carries ``clearance`` and ``track_width`` in mm. We locate the project file
    by stem first (``foo.kicad_pcb`` -> ``foo.kicad_pro``); if that's absent we
    fall back to any single ``.kicad_pro`` in the same directory.

    Defensive by contract: a missing project file, malformed JSON, or any
    absent key returns ``(None, None)`` — this never raises, so callers can
    treat it as "no design rules found" and fall through to KRT's defaults.
    """
    cls = _default_netclass(pcb_path)
    if cls is None:
        return (None, None)
    cl = cls.get("clearance")
    tw = cls.get("track_width")
    return (float(cl) if isinstance(cl, (int, float)) else None,
            float(tw) if isinstance(tw, (int, float)) else None)
