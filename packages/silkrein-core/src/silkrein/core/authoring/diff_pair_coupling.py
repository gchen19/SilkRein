"""The rules that hold a differential pair TOGETHER (#687).

:mod:`.diff_pair_impedance` solves a pair's width at a gap and records the
target. A width at a gap is only that impedance while the two legs run side by
side at the gap, and the ``zdiff`` rule's ``diff_pair_gap (opt …)`` does not say
so: KiCad takes ``opt`` as what the interactive router aims for and reports
nothing for a pair drawn 20 mm apart. This module writes the rules that do:

* ``diff_pair_gap`` with a min and a max, as a WARNING. KiCad checks every
  stretch where a P and an N segment run parallel, so the pad stubs of a good
  route (1.27 mm pitch pads: 1.03 mm apart) are reported too;
* ``diff_pair_uncoupled`` with a max, as an ERROR. KiCad counts a stretch
  outside the gap rule's band as uncoupled, so this one judges the whole route:
  the fan-outs may use up the budget, two separate tracks cannot;
* ``skew`` per pair, by net name, so two pairs of one class are not compared.

KiCad recognises a pair by its net names (:func:`kicad_pairs`): ``+``/``-`` or
``P``/``N``, optionally followed by digits. ``USB_DP`` / ``USB_DM`` is no pair to
it, and its gap and uncoupled-length checks skip those nets in silence. The skew
rule names the nets and still fires; :func:`naming_note` says the rest in the
build's warnings, and ``analyze_impedance`` measures the pair from the copper
whatever it is called.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from fnmatch import fnmatchcase
from pathlib import Path

from ..analysis.diff_pairs import find_diff_pairs
from ..legacy_emit import legacy_emit_diff_pairs

#: The gap may move this far from the solved one: 20 %, which moves Zdiff 3-7 %
#: on the 4- and 2-layer JLC stackups, inside the usual 10 % tolerance. Never
#: tighter than 20 um: KRT lays a coupled run up to ~10 um off the gap it is given.
GAP_TOLERANCE = 0.20
GAP_TOLERANCE_MIN_MM = 0.02

#: Length either leg may run outside the gap band, both fan-outs together. A
#: coupled KRT route between two 1.27 mm-pitch packages leaves 2.4 mm; 5 mm is
#: about 30 ps on FR4. ``max_uncoupled_mm`` in the target entry overrides it.
MAX_UNCOUPLED_MM = 5.0

#: Length difference between the legs: 2 mm is about 12 ps on FR4.
#: ``max_skew_mm`` in the target entry overrides it.
MAX_SKEW_MM = 2.0

_KICAD_LEG = re.compile(r"^(?P<stem>.+)(?P<pol>[+\-PN])(?P<tail>[0-9_]*)$", re.DOTALL)
_OPPOSITE = {"+": "-", "-": "+", "P": "N", "N": "P"}


def gap_band(gap_mm: float) -> tuple[float, float]:
    """``(min, max)`` edge-to-edge gap a pair solved at ``gap_mm`` may run at."""
    tol = max(GAP_TOLERANCE * gap_mm, GAP_TOLERANCE_MIN_MM)
    return round(max(gap_mm - tol, 0.0), 4), round(gap_mm + tol, 4)


def kicad_pairs(a: str, b: str) -> bool:
    """True when KiCad's DRC takes nets ``a`` and ``b`` for one differential
    pair (read off kicad-cli 10.0.9: ``USB_D+``/``USB_D-``, ``RX_P1``/``RX_N1``
    are; ``USB_DP``/``USB_DM``, ``TX_P_A``/``TX_N_A``, ``CANH``/``CANL`` are not)."""
    m = _KICAD_LEG.match(a)
    return bool(m) and b == f"{m['stem']}{_OPPOSITE[m['pol']]}{m['tail']}"


def class_pairs(nets: list[str], *, differential: bool = True,
                by_name: Callable[[list[str]], list[tuple[str, str]]] = find_diff_pairs,
                ) -> tuple[list[tuple[str, str]], list[str]]:
    """``([(positive, negative) …], nets left over)`` of one net class: by the
    product's recogniser (:mod:`..analysis.diff_pairs`), then by KiCad's own naming, then
    — in a class KNOWN to be ``differential`` — two nets left over are that pair, whatever they are
    called. KiCad saves a ``diff_pair_gap`` on every class, so that field alone
    does not make one: ``Power`` with ``+3V3`` and ``+5V`` is no pair."""
    names = sorted({str(n) for n in nets})
    pairs = by_name(names)
    left = [n for n in names if not any(n in p for p in pairs)]
    for a in list(left):
        b = next((n for n in left if n != a and kicad_pairs(a, n)), None)
        if a in left and b is not None:
            pairs.append((a, b) if _KICAD_LEG.match(a)["pol"] in "+P" else (b, a))
            left = [n for n in left if n not in (a, b)]
    if differential and len(left) == 2:
        pairs.append((left[0], left[1]))
        left = []
    return pairs, left


def legacy_emit_class_pairs(nets: list[str], *, differential: bool = True
                            ) -> tuple[list[tuple[str, str]], list[str]]:
    """:func:`class_pairs` as the files a build or a route writes follow it: by the frozen
    names of :mod:`..legacy_emit` (#852). A check calls :func:`class_pairs`."""
    return class_pairs(nets, differential=differential, by_name=legacy_emit_diff_pairs)


def coupling_limits(entry: dict | None) -> dict[str, float]:
    """``{max_uncoupled_mm, max_skew_mm}`` of a target, from its
    ``impedance_targets`` entry where that gives a positive number."""
    out = {"max_uncoupled_mm": MAX_UNCOUPLED_MM, "max_skew_mm": MAX_SKEW_MM}
    for key in out:
        try:
            value = float((entry or {}).get(key) or 0)
        except (TypeError, ValueError):
            continue
        if 0 < value < float("inf"):
            out[key] = value
    return out


def naming_note(netclass: str, pairs: list[tuple[str, str]], left: list[str]) -> list[str]:
    """What KiCad's DRC will not check of this class, one sentence per reason."""
    out = []
    unseen = [f"{p} / {n}" for p, n in pairs if not kicad_pairs(p, n)]
    if unseen:
        out.append(
            f"net class {netclass!r}: KiCad does not take {', '.join(unseen)} for a "
            f"differential pair (it pairs names ending in +/- or P/N), so its DRC "
            f"checks their skew but not their gap or uncoupled length; "
            f"analyze_impedance measures both from the copper, or rename the nets "
            f"(…_P / …_N)")
    if left:
        out.append(
            f"net class {netclass!r}: no partner found for {', '.join(left)}, so no "
            f"skew rule was written for {'it' if len(left) == 1 else 'them'}")
    return out


def note_pairs(record: dict, nets: list[str], entry: dict | None) -> None:
    """Add to a solved class's ``record``: its ``pairs``, its coupling limits,
    and :func:`naming_note` under ``notes``."""
    pairs, left = legacy_emit_class_pairs(nets)
    record["pairs"] = [list(p) for p in pairs]
    record.update(coupling_limits(entry))
    notes = naming_note(record["netclass"], pairs, left)
    if notes:
        record["notes"] = [*(record.get("notes") or []), *notes]


def _token(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", name)


def _quoted(name: str) -> str:
    return name.replace("\\", "\\\\").replace("'", "\\'")


def pair_band_rules(records: list[dict]) -> list[str]:
    """The gap-band and uncoupled-length rules of each solved class
    (``records`` as :func:`~.diff_pair_impedance.solve_diff_pair_classes`
    returns them). They go AFTER the ``zdiff`` rules, whose ``diff_pair_gap``
    has no limit: the last matching rule wins in KiCad. The band is on every
    layer: a pair solved for In1 and routed 20 mm apart on F.Cu is not coupled
    there either."""
    blocks: list[str] = []
    for r in records:
        cls, gap = str(r["netclass"]), float(r["gap_mm"])
        lo, hi = gap_band(gap)
        cond = f"\t(condition \"A.NetClass == '{_quoted(cls)}'\")\n"
        blocks += [
            (f'(rule "pair_gap_{_token(cls)}"\n\t(severity warning)\n{cond}'
             f"\t(constraint diff_pair_gap (min {lo:.4g}mm) (opt {gap:.4g}mm) "
             f"(max {hi:.4g}mm)))"),
            (f'(rule "pair_uncoupled_{_token(cls)}"\n{cond}'
             f"\t(constraint diff_pair_uncoupled "
             f"(max {r.get('max_uncoupled_mm', MAX_UNCOUPLED_MM):.4g}mm)))")]
    return blocks


def pair_skew_rules(records: list[dict]) -> list[str]:
    """One ``skew`` rule per pair of each solved class. They go BEFORE the
    ``length_match`` rules, so a skew the caller asked for replaces this one."""
    blocks: list[str] = []
    for r in records:
        blocks += [
            (f'(rule "pair_skew_{_token(str(r["netclass"]))}_{i}"\n'
             f"\t(condition \"A.NetName == '{_quoted(p)}' || A.NetName == '{_quoted(n)}'\")\n"
             f"\t(constraint skew (max {r.get('max_skew_mm', MAX_SKEW_MM):.4g}mm)))")
            for i, (p, n) in enumerate(r.get("pairs") or (), 1)]
    return blocks


# --- reading them back ---------------------------------------------------------

_RULE = re.compile(r'\(rule\s+"(?P<name>zdiff|pair_uncoupled_)[^"]*"(?P<body>.*?)(?=\(rule\s|\Z)',
                   re.DOTALL)
_CLASS = re.compile(r"A\.NetClass\s*==\s*'(?P<cls>[^']+)'")
_GAP = re.compile(r"\(constraint\s+diff_pair_gap\s[^\n]*?\(opt\s+([\d.]+)mm\)")
_UNCOUPLED = re.compile(r"\(constraint\s+diff_pair_uncoupled\s+\(max\s+([\d.]+)mm\)")


def recorded_diff_classes(pcb_path: Path | str) -> dict[str, dict]:
    """``{netclass: {target_ohm, gap_mm, max_uncoupled_mm}}`` recorded in the
    ``.kicad_dru`` beside ``pcb_path``; ``gap_mm`` is ``None`` when the rule
    gives none. A file written before the coupling rules reads with the default
    limit. ``{}`` with no file or no recorded target."""
    from .diff_pair_impedance import diff_targets_from_dru
    dru = Path(pcb_path).with_suffix(".kicad_dru")
    out = {cls: {"target_ohm": z, "gap_mm": None, "max_uncoupled_mm": MAX_UNCOUPLED_MM}
           for cls, z in diff_targets_from_dru(dru).items()}
    if not out:
        return {}
    for m in _RULE.finditer(dru.read_text()):
        named = _CLASS.search(m["body"])
        if named is None or named["cls"] not in out:
            continue
        for key, pattern in (("gap_mm", _GAP), ("max_uncoupled_mm", _UNCOUPLED)):
            if (got := pattern.search(m["body"])) is not None:
                out[named["cls"]][key] = float(got[1])
    return out


def nets_by_pair_class(pcb_path: Path | str, net_names: list[str]) -> dict[str, dict]:
    """``{netclass: {"class": its dict, "nets": [board nets …]}}`` of every
    non-Default class with a ``diff_pair_gap`` in the ``.kicad_pro`` beside
    ``pcb_path`` that a net of the board is assigned to. ``{}`` with no
    readable project."""
    try:
        doc = json.loads(Path(pcb_path).with_suffix(".kicad_pro").read_text())
        ns = doc.get("net_settings") or {}
        classes = {str(c["name"]): c for c in ns.get("classes") or ()
                   if c.get("diff_pair_gap") and c.get("name") != "Default"}
        patterns = [(str(p["pattern"]), str(p["netclass"]))
                    for p in ns.get("netclass_patterns") or ()]
        assigned = dict(ns.get("netclass_assignments") or {})
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}
    out: dict[str, dict] = {}
    for net in sorted({n for n in net_names if n}):
        given = assigned.get(net)
        named = ([given] if isinstance(given, str) else list(given or ())) + [
            cls for pat, cls in patterns if pat == net or fnmatchcase(net, pat)]
        cls = next((c for c in named if c in classes), None)
        if cls is not None:
            out.setdefault(cls, {"class": classes[cls], "nets": []})["nets"].append(net)
    return out
