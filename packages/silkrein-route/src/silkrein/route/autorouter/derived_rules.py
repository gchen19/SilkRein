"""Rules a router needs and the board never states as routing rules (#446).

Two of KiCad's DRC checks grade routed copper against numbers that are in the
board file and in no net class, so a router that keeps every rule it is given
still fails them (#434: 61 to 98 % of each arm's net-new errors on the D3 bench):

``solder_mask_bridge``
    A pad's solder-mask opening is its copper grown by a margin (the pad's
    ``solder_mask_margin``, else its footprint's, else the board's
    ``pad_to_mask_clearance``). Where the margin is wider than the clearance a
    track of another net keeps to that pad, the track lies in the opening.
``annular_width``
    A via built to its net class, where the class's own ring is under the
    board's ``min_via_annular_width``.

This module derives the two rules and writes them on a **staged copy** of the
board, in the form routers already read:

* a per-pad ``(clearance N)`` override, ``N`` = margin + mask web + ``EPS_MM``,
  only on a pad whose present clearance (its override, its footprint's, else
  its net class's) is smaller. Per pad, so one 3 mm opening does not widen
  every net's clearance. A pad's own net still reaches it: a clearance is
  between different nets.
* the net class's via diameter raised to drill + 2 x minimum ring.

The designer's rules are not changed. :func:`restore_pad_clearances` takes the
overrides back out of the routed board (pads are matched by uuid), and the
staged project is never copied over the original. A pad with no uuid is left
alone and counted in ``pads_without_uuid``.

KRT and Trouting read the pad override natively. pcbnew's DSN export drops it,
so :mod:`pad_clearance_dsn` writes it back as a pin clearance class (#489). A
router known to do neither is named in the result's ``not_held``.
"""
from __future__ import annotations

import json
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from silkrein.core.drc import require_readable_project
from silkrein.core.kicad_files import project_error

EPS_MM = 0.01
_NUM = r"(-?[\d.]+(?:[eE]-?\d+)?)"


def _children(text: str, start: int) -> Iterator[tuple[str, int, int]]:
    """Direct child lists of the list opening at ``text[start] == '('``, as
    ``(head, begin, end)`` with ``text[begin:end]`` the whole child."""
    depth, i, n = 0, start, len(text)
    child = -1
    while i < n:
        ch = text[i]
        if ch == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif ch == "(":
            depth += 1
            if depth == 2:
                child = i
        elif ch == ")":
            depth -= 1
            if depth == 1:
                m = re.match(r"\(\s*([^\s()\"]+)", text[child:child + 80])
                yield (m.group(1) if m else ""), child, i + 1
            elif depth == 0:
                return
        i += 1


def _value(text: str, begin: int, end: int) -> float | None:
    m = re.match(rf"\(\s*\S+\s+{_NUM}\s*\)", text[begin:end])
    return float(m.group(1)) if m else None


def _string(text: str, begin: int, end: int) -> str | None:
    m = re.search(r'(?:"((?:[^"\\]|\\.)*)"|\s([^\s()"]+))\s*\)$', text[begin:end])
    return m[m.lastindex] if m else None


@dataclass
class PadRule:
    uuid: str
    ref: str
    pad: str
    net: str
    margin_mm: float
    clearance_mm: float                 # the override the staged board carries
    was_mm: float | None                # the pad's own override before, if any


@dataclass
class DerivedRules:
    pad_rules: list[PadRule] = field(default_factory=list)
    via_classes: list[dict] = field(default_factory=list)
    pads_without_uuid: int = 0
    mask_web_mm: float = 0.0

    def summary(self) -> dict:
        by_margin: dict[str, int] = {}
        for r in self.pad_rules:
            key = f"{r.clearance_mm:g}"
            by_margin[key] = by_margin.get(key, 0) + 1
        return {"pad_clearance_overrides": len(self.pad_rules),
                "pad_clearance_mm": dict(sorted(by_margin.items(), key=lambda kv: float(kv[0]))),
                "pads_without_uuid": self.pads_without_uuid,
                "mask_web_mm": self.mask_web_mm,
                "via_classes": self.via_classes}


def _pattern(text: str) -> list[re.Pattern]:
    """A net-class pattern as KiCad reads it: a wildcard with ``*`` and ``?`` (``D[0]`` names
    that net), or a regular expression, or a bus, whose members are patterns each.
    ``USB{DP DM}`` holds the nets ``DP`` and ``DM``; ``~{RST}`` is a name with a bar over it."""
    def members(name: str) -> list[str]:
        if m := re.fullmatch(r"((?:[^\s{}]*[^\s{}~])?)\{([^{}]+)\}", name):
            return [one for word in m[2].split() for one in members(word)]
        if m := re.fullmatch(r"([^\s\[\]{}]*)\[(\d+)\.\.(\d+)\]([-+PN]*)", name):
            low, high = sorted((int(m[2]), int(m[3])))
            return [f"{m[1]}{k}{m[4]}" for k in range(low, high + 1)]
        return [name]
    ways = [re.compile(f"^{re.escape(text)}$")]
    for name in members(text):
        ways.append(re.compile(
            "^" + re.escape(name).replace(r"\*", ".*").replace(r"\?", ".") + "$"))
        flags = re.match(r"(?:\(\?[a-zA-Z]+\))*", name)[0]
        try:                        # with "VBUS|HV" KiCad takes VBUS_SENSE, but not MAIN_HV
            ways.append(re.compile(f"{flags}^{name[len(flags):]}$"))
        except re.error:
            continue
    return ways


def _number(said, otherwise: float) -> float:
    return said if isinstance(said, (int, float)) else otherwise


def class_clearance_of(pro: dict | None):
    """``net name -> its clearance (mm)`` from a ``.kicad_pro``, as KiCad 10 works it out
    (measured, #491): a net is in every class that names it or has a pattern for it, and the
    first by ``priority`` (none counts as -1), then by name, to state a clearance gives it;
    KiCad 8 and before (settings version 3) wrote no priority, there the first in the file.
    Else ``Default`` does, which is one of a net's classes only where the project says so, and
    the only one of a pad without a net."""
    settings = (pro or {}).get("net_settings") or {}
    classes = {str(c.get("name")): c for c in settings.get("classes") or []}
    default = float((classes.get("Default") or {}).get("clearance") or 0.0)
    version = _number((settings.get("meta") or {}).get("version"), 4)
    order = ({name: (name == "Default", k) for k, name in enumerate(classes)} if version < 4 else
             {name: (_number(one.get("priority"), -1), name) for name, one in classes.items()})
    ranked = sorted(classes, key=order.get)
    stated = [(name, float(classes[name]["clearance"])) for name in ranked
              if classes[name].get("clearance") is not None]
    assigned = settings.get("netclass_assignments") or {}
    said = [(p.get("pattern", ""), p.get("netclass"))
            for p in settings.get("netclass_patterns") or []]
    if version < 3:                                         # KiCad 6: in the class itself
        said += [(net, name) for name, one in classes.items() for net in one.get("nets") or []]
    patterns = [(_pattern(str(text)), name) for text, name in said]

    def lookup(net: str) -> float:
        if not net:
            return default
        named = assigned.get(net) or []
        names = {*([named] if isinstance(named, str) else named),
                 *(name for ways, name in patterns if any(way.match(net) for way in ways))}
        return next((clearance for name, clearance in stated if name in names), default)
    return lookup


def _setup_number(text: str, name: str) -> float:
    m = re.search(rf"\(\s*{name}\s+{_NUM}\s*\)", text)
    return float(m.group(1)) if m else 0.0


def _ceil_um10(x: float) -> float:
    return math.ceil(x * 100 - 1e-9) / 100


def _has(layers: str, kind: str) -> bool:
    return bool(re.search(rf'"(?:[FB]|\*|In\d+)\.{kind}"', layers))


def _read_footprint(text: str, fb: int) -> tuple[float | None, float | None, str, list]:
    """``(mask margin, clearance, reference, pad spans)`` of one footprint."""
    margin = clr = None
    ref, pads = "", []
    for h, b, e in _children(text, fb):
        if h == "solder_mask_margin":
            margin = _value(text, b, e)
        elif h == "clearance":
            clr = _value(text, b, e)
        elif h in ("property", "fp_text"):              # fp_text: KiCad 7 and before
            m = re.match(r'\((?:property "Reference"|fp_text reference)'
                         r'\s+(?:"((?:[^"\\]|\\.)*)"|([^\s()"]+))', text[b:e])
            ref = m[m.lastindex] if m else ref
        elif h == "pad":
            pads.append((b, e))
    return margin, clr, ref, pads


def _read_pad(text: str, pb: int) -> dict:
    pad: dict = {"margin": None, "own": None, "own_span": None, "layers": "",
                 "uuid": None, "net": None}
    for h, b, e in _children(text, pb):
        if h == "solder_mask_margin":
            pad["margin"] = _value(text, b, e)
        elif h == "clearance":
            pad["own"], pad["own_span"] = _value(text, b, e), (b, e)
        elif h == "layers":
            pad["layers"] = text[b:e]
        elif h in ("uuid", "net"):
            pad[h] = _string(text, b, e)
    return pad


def stated_clearance(own: float | None, footprint: float | None) -> float | None:
    """The clearance a pad has of its own, ``None`` where its net class gives it. KiCad: the
    pad's beats its footprint's, and one above 0 the net class. Older files write
    -0.000001 for none (#1069)."""
    said = footprint if own is None else own
    return said if said and said > 0 else None


def derive(pcb_text: str, pro: dict | None, *, web: bool = True) -> tuple[str, DerivedRules]:
    """The staged board text and what was derived. ``pro`` is the board's
    project (net-class clearances, minimum ring); ``None`` reads every class
    clearance as 0, so every pad with a margin gets an override."""
    out = DerivedRules(mask_web_mm=_setup_number(pcb_text, "solder_mask_min_width"))
    board_margin = _setup_number(pcb_text, "pad_to_mask_clearance")
    extra = (out.mask_web_mm if web else 0.0) + EPS_MM
    class_clr = class_clearance_of(pro)
    edits: list[tuple[int, int, str]] = []
    for head, fb, _fe in _children(pcb_text, pcb_text.index("(")):
        if head not in ("footprint", "module"):
            continue
        fp_margin, fp_clr, ref, pads = _read_footprint(pcb_text, fb)
        for pb, pe in pads:
            pad = _read_pad(pcb_text, pb)
            if not (_has(pad["layers"], "Cu") and _has(pad["layers"], "Mask")):
                continue
            margin = next((m for m in (pad["margin"], fp_margin) if m is not None), board_margin)
            if margin <= 0:
                continue
            need = _ceil_um10(margin + extra)
            have = stated_clearance(pad["own"], fp_clr) or class_clr(pad["net"] or "")
            if have >= need:
                continue
            if not pad["uuid"]:
                out.pads_without_uuid += 1
                continue
            m = re.match(r'\(pad\s+"((?:[^"\\]|\\.)*)"', pcb_text[pb:pe])
            out.pad_rules.append(PadRule(pad["uuid"], ref, m.group(1) if m else "",
                                         pad["net"] or "", margin, need, pad["own"]))
            b, e = pad["own_span"] or (pe - 1, pe - 1)
            edits.append((b, e, f"(clearance {need:g})"))
    for b, e, new in sorted(edits, reverse=True):
        pcb_text = pcb_text[:b] + new + pcb_text[e:]
    return pcb_text, out


def clamp_class_vias(pro: dict) -> list[dict]:
    """Raise, in place, every net-class via whose ring is under the board's
    minimum to drill + 2 x minimum. A class whose drill is under the board's
    minimum hole is left alone: it is not a via this step can make legal."""
    rules = ((pro.get("board") or {}).get("design_settings") or {}).get("rules") or {}
    ring = float(rules.get("min_via_annular_width") or 0.0)
    min_hole = float(rules.get("min_through_hole_diameter") or 0.0)
    changed = []
    for c in (pro.get("net_settings") or {}).get("classes") or []:
        dia, drill = float(c.get("via_diameter") or 0.0), float(c.get("via_drill") or 0.0)
        if not (dia and drill) or drill < min_hole:
            continue
        need = _ceil_um10(drill + 2 * ring)
        if dia < need:
            changed.append({"class": c.get("name"), "via_diameter_mm": need, "was_mm": dia,
                            "via_drill_mm": drill})
            c["via_diameter"] = need
    return changed


def _project(pcb: Path, allow_builtin_rules: bool) -> dict | None:
    """The board's project; ``None`` without one, and for one that cannot be read when the
    caller asked for KiCad's built-in rules. Else that one is refused (#1061)."""
    pro_path = pcb.with_suffix(".kicad_pro")
    require_readable_project(pcb, allow_builtin_rules=allow_builtin_rules)
    if not pro_path.is_file() or project_error(pro_path):
        return None
    return json.loads(pro_path.read_bytes())        # bytes: KiCad reads past a byte-order mark


def stage(pcb: Path, staged: Path, *, web: bool = True,
          allow_builtin_rules: bool = False) -> DerivedRules:
    """Write ``staged`` (and its ``.kicad_pro``, when ``pcb`` has one) with the
    derived rules. ``staged`` must not be ``pcb``."""
    pro = _project(pcb, allow_builtin_rules)
    text, rules = derive(pcb.read_text(errors="replace"), pro, web=web)
    staged.write_text(text)
    if pro is not None:
        rules.via_classes = clamp_class_vias(pro)
        staged.with_suffix(".kicad_pro").write_text(json.dumps(pro, indent=2) + "\n")
    return rules


def restore_pad_clearances(routed_text: str, rules: DerivedRules) -> tuple[str, int]:
    """Take the staged overrides back out of a routed board: each pad named in
    ``rules`` gets the override it had before (or none). Returns the text and
    the number of pads restored."""
    want = {r.uuid: r for r in rules.pad_rules}
    edits: list[tuple[int, int, str]] = []
    root = routed_text.index("(")
    for head, fb, _fe in _children(routed_text, root):
        if head not in ("footprint", "module"):
            continue
        for h, pb, _pe in _children(routed_text, fb):
            if h != "pad":
                continue
            span = uuid = None
            for k, b, e in _children(routed_text, pb):
                if k == "clearance":
                    span = (b, e)
                elif k == "uuid":
                    uuid = _string(routed_text, b, e)
            rule = want.get(uuid or "")
            if rule is None or span is None:
                continue
            new = f"(clearance {rule.was_mm:g})" if rule.was_mm is not None else ""
            edits.append((span[0], span[1], new))
    for b, e, new in sorted(edits, reverse=True):
        routed_text = routed_text[:b] + new + routed_text[e:]
    return routed_text, len(edits)
