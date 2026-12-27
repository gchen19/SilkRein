"""Rename a net in an existing (brownfield) hierarchical schematic (SR-2603).

The fourth circuit edit of SR-2583. ``add_part`` / ``remove_part`` /
``connect_pins`` change one sheet file; a net's name is carried by every item
that names it, often in several files (``schematic_rename_project``): local
labels on one sheet, global labels on every sheet, a hierarchical label in a
sub-sheet AND the matching pin of every sheet symbol that draws it.

``rename_net`` finds them all, rewrites ONLY their name tokens (every other byte
of every file stays the user's), and lets kicad-cli decide: the edited project's
netlist must be the old one with the same partition and exactly the asked-for
name changed — or nothing is written. Several files are staged, verified
together and then written together, so a rename never lands half-way.

Refused by name, nothing written:

* a POWER net (``GND``, ``+3V3``) unless ``power=True``: its name is the
  ``Value`` of every power symbol of the rail, project-wide; with the opt-in the
  glyphs are swapped (``schematic_rename_power``, SR-2659), and a ground-class
  rail needs ``allow_ground=True`` as well;
* an auto-named net (``Net-(R1-Pad2)``): no label to rename — the error gives
  the ``connect_pins(net=…)`` call that names it;
* a ``new`` name another net already uses (that is a merge), both nets named;
* a local / hierarchical net on a sheet file drawn more than once: the label
  names the net in EVERY instance; ``scope="all_instances"`` renames them all.
"""
from __future__ import annotations

import difflib
from collections import Counter
from pathlib import Path

from . import schematic_rename_power as RP
from .schematic_circuit_verify import netlist_delta, partition
from .schematic_edit import EditError
from .schematic_edit_verify import _AUTO_NET_PREFIXES, _erc_delta, _lex_delta
from .schematic_rename_project import (
    Carrier,
    Project,
    couple,
    load_project,
    root_of_path,
    same_sheet,
)
from .schematic_rename_verify import netlist_of, run_both, unrename_erc, write_all
from .schematic_splice import sexpr_quote

SCOPES = ("net", "all_instances")
_BAD_CHARS = ("/", "\n", "\r", "\t")


def _prefix(name: str) -> str:
    return name[:name.rfind("/") + 1]


def renamed_to(name: str, new: str) -> str:
    """The netlist name ``name`` takes when its label text becomes ``new``."""
    return _prefix(name) + new


def _is_auto(name: str) -> bool:
    return name.startswith(_AUTO_NET_PREFIXES) or "/Net-(" in name \
        or "/unconnected-(" in name


def _net_names(nl: dict) -> dict[str, list]:
    return {str(n.get("name") or ""): n["nodes"] for n in nl.get("nets", []) if n.get("nodes")}


def _name_counts(nl: dict) -> Counter:
    return Counter(str(n.get("name") or "") for n in nl.get("nets", []) if n.get("nodes"))


def _resolve(proj: Project, p: Path, old: str, nets: dict[str, list]) -> list[str]:
    """The netlist net(s) ``old`` names: the exact name, else the nets whose last
    path component is ``old`` (narrowed to ``p``'s sheet when that helps)."""
    if old in nets:
        return [old]
    cands = sorted(n for n in nets if n.endswith("/" + old.lstrip("/")))
    sf = proj.sheets.get(p.resolve())
    if sf is not None and len(cands) > 1:
        mine = [n for n in cands if _prefix(n) in sf.names]
        cands = mine or cands
    if not cands:
        close = difflib.get_close_matches(old, list(nets), n=6, cutoff=0.5)
        msg = (f"no net named {old!r} in the netlist of {proj.root.name}"
               + (f"; close: {', '.join(close)}" if close else "")
               + " (give the netlist name, e.g. '/Sheet/NAME', or the label text; a "
                 "label on no pin makes no net)")
        raise EditError(msg)
    if len(cands) > 1:
        files = {id(proj.sheet_named(_prefix(n))) for n in cands}
        if len(files) != 1 or None in {proj.sheet_named(_prefix(n)) for n in cands}:
            msg = (f"{old!r} names {len(cands)} different nets: {', '.join(cands)} — "
                   "give the full netlist name")
            raise EditError(msg)
    return cands


def _auto_pointer(proj: Project, name: str, nodes: list, new: str) -> str:
    ref, pin = str(nodes[0]["ref"]), str(nodes[0]["pin"])
    where = next((sf.path.name for sf in proj.sheets.values()
                  if sf.doc.sheet.instances_of(ref)), "<the sheet that holds it>")
    return (f"{name!r} is KiCad's auto-name for a net no label names: there is nothing "
            f"to rename. Name it by adding a label — connect_pins(sch_path="
            f"'{where}', pin='{ref}.{pin}', net='{new}') — refused")


def _start(proj: Project, targets: list[str], text: str) -> list[Carrier]:
    if "/" not in targets[0]:
        return [c for c in proj.all()
                if c.kind in ("global_label", "power") and c.name == text]
    out = []
    for t in targets:
        sf = proj.sheet_named(_prefix(t))
        if sf is not None:
            out += [c for c in sf.carriers if c.name == text and c.kind in (
                "label", "hierarchical_label", "sheet_pin")]
    return out


def _conflicts(proj: Project, group: list[Carrier], new: str) -> list[Carrier]:
    """Carriers already named ``new`` that the renamed ones would join by name."""
    out = []
    for c in group:
        if c.kind != "sheet_pin":
            out += same_sheet(c, new)
        if c.kind in ("label", "hierarchical_label"):
            out += [o for o in proj.all() if o.kind == "sheet_pin" and o.name == new
                    and o.child == c.sheet.path and c.kind == "hierarchical_label"]
        elif c.kind in ("global_label", "power"):
            out += [o for o in proj.all() if o.name == new
                    and o.kind in ("global_label", "power")]
        elif c.kind == "sheet_pin":
            out += [o for o in c.sheet.carriers if o.kind == "sheet_pin"
                    and o.child == c.child and o.name == new]
            kid = proj.sheets.get(c.child)
            out += [o for o in (kid.carriers if kid else ())
                    if o.kind == "hierarchical_label" and o.name == new]
    return list({id(o): o for o in out}.values())


def _refuse_merge(proj, group, targets, nets, new) -> None:
    for t in targets:
        other = renamed_to(t, new)
        if other in nets:
            msg = (f"renaming {t!r} to {new!r} would merge it with the existing net "
                   f"{other!r} ({len(nets[other])} pin(s)): that is a merge, not a "
                   "rename — refused")
            raise EditError(msg)
    hit = _conflicts(proj, group, new)
    if hit:
        c = hit[0]
        msg = (f"renaming {targets[0]!r} to {new!r} would join it to the {c.kind} "
               f"{new!r} already on {c.sheet.path.name} at {c.describe()['at']} — two "
               "nets would merge: refused")
        raise EditError(msg)


def _refuse_instances(group: list[Carrier], targets: list[str], scope: str) -> None:
    # A global label makes its sheet's same-named labels one net in every instance.
    one_net = {id(c.sheet) for c in group if c.kind == "global_label"}
    multi = [c for c in group if id(c.sheet) not in one_net and len(c.sheet.names) > 1]
    if not multi or scope == "all_instances" or any(c.kind == "power" for c in group):
        # A power net is ONE global net in every instance: nothing extra moves.
        return
    sf = multi[0].sheet
    msg = (f"{sf.path.name} is drawn {len(sf.names)} times ({', '.join(sf.names)}): its "
           f"{multi[0].kind} {multi[0].name!r} names the net in every instance, so this "
           f"edit would rename more than {targets[0]!r} — refused. Pass "
           "scope='all_instances' to rename it in every instance")
    raise EditError(msg)


def gate(before_nl, after_nl, targets: list[str], new: str, scope: str) -> str | None:
    """Why the edited netlist is not the rename asked for (``None`` when it is)."""
    if after_nl is None:
        return "kicad-cli netlist export of the edited project failed"
    gb, ga = partition(before_nl), partition(after_nl)
    if set(gb) != set(ga):
        return (f"the pin partition changed ({len(set(gb) - set(ga))} net(s) gone, "
                f"{len(set(ga) - set(gb))} new) — a rename must not join or split nets")
    renamed = {k: (gb[k], ga[k]) for k in gb if gb[k] != ga[k]}
    want = {k for k in gb if gb[k] in targets}
    wrong = [f"{b} -> {a}" for b, a in renamed.values() if a != renamed_to(b, new)]
    extra = [gb[k] for k in renamed if k not in want]
    missing = [gb[k] for k in want if k not in renamed]
    if wrong or missing or (extra and scope == "net"):
        return ("the netlist does not show exactly the asked-for rename: "
                + "; ".join(filter(None, [
                    wrong and f"renamed wrongly: {', '.join(wrong[:6])}",
                    missing and f"not renamed: {', '.join(missing[:6])}",
                    extra and f"also renamed: {', '.join(extra[:6])}"])))
    # The partition is keyed by pin sets; two nets with the same pins (duplicate
    # references) would share a key. The NAME multiset is checked as well.
    nb, na = _name_counts(before_nl), _name_counts(after_nl)
    gone, came = nb - na, na - nb
    if not set(targets) <= set(gone) or Counter(
            {renamed_to(n, new): c for n, c in gone.items()}) != came \
            or (scope == "net" and set(gone) != set(targets)):
        return (f"the netlist's net names moved other than asked: gone "
                f"{sorted(gone)[:6]}, new {sorted(came)[:6]}")
    return None


def _validate(old: str, new: str, scope: str) -> None:
    if scope not in SCOPES:
        msg = f"scope is one of {SCOPES}, got {scope!r}"
        raise EditError(msg)
    if not isinstance(new, str) or not new.strip() or any(ch in new for ch in _BAD_CHARS):
        msg = f"new name {new!r} must be non-empty text without '/', tabs or newlines"
        raise EditError(msg)
    if new == old.rsplit("/", 1)[-1]:
        msg = f"{old!r} is already called {new!r}"
        raise EditError(msg)


def plan(proj: Project, p: Path, old: str, new: str, nets: dict, scope: str, *,
         power: bool = False, allow_ground: bool = False) -> dict:
    """Pure core: which carriers change, and the staged text of every file."""
    targets = _resolve(proj, p, old, nets)
    if any(_is_auto(t) for t in targets):
        raise EditError(_auto_pointer(proj, targets[0], nets[targets[0]], new))
    text = targets[0].rsplit("/", 1)[-1]
    if scope == "all_instances" and "/" in targets[0]:
        sf = proj.sheet_named(_prefix(targets[0]))
        targets = sorted({n + text for n in (sf.names if sf else [])} & set(nets)) or targets
    start = _start(proj, targets, text)
    if not start:
        msg = (f"no label, global label, hierarchical label or sheet pin with the text "
               f"{text!r} carries {targets[0]!r}; the name comes from elsewhere — refused")
        raise EditError(msg)
    group = couple(proj, start, text)
    RP.refuse(group, targets[0], new, power=power, allow_ground=allow_ground)
    _refuse_instances(group, targets, scope)
    _refuse_merge(proj, group, targets, nets, new)
    for c in group:
        if c.token is not None:
            c.sheet.doc.replace(*c.token, sexpr_quote(new))
    swap = RP.stage(proj, group, new) if any(c.kind == "power" for c in group) else None
    staged = {sf.path: sf.doc.result() for sf in proj.sheets.values()
              if any(c.sheet is sf for c in group)}
    return {"targets": targets, "text": text, "group": group, "staged": staged,
            "originals": {f: proj.sheets[f].text for f in staged}, "power": swap}


def rename_net(sch_path: str, old: str, new: str, *, scope: str = "net",
               apply: bool = True, out_dir: str | None = None,
               lens: str = "production", cli=None, power: bool = False,
               allow_ground: bool = False) -> dict:
    """Rename one net across the hierarchy; see the module docstring."""
    out: dict = {"ok": False, "op": "rename_net", "sch_path": str(sch_path),
                 "old": old, "new": new, "scope": scope, "written": None}
    p = Path(sch_path)
    if not p.is_file():
        return {**out, "error": f"schematic not found: {sch_path}"}
    try:
        root, pl = _prepare(p, old, new, scope, cli, power, allow_ground)
    except EditError as e:
        return {**out, "error": str(e)}
    return _verify_and_write(out, root, pl, new, scope, apply, out_dir, lens, cli)


def _prepare(p: Path, old: str, new: str, scope: str, cli, power: bool = False,
             allow_ground: bool = False) -> tuple[Path, dict]:
    _validate(old, new, scope)
    root = root_of_path(p).resolve()
    proj = load_project(root)
    if p.suffix == ".kicad_sch" and p.resolve() not in proj.sheets:
        msg = (f"{p.name} is not drawn anywhere under {root.name}: kicad-cli never "
               "sees it, so a rename there cannot be verified — refused")
        raise EditError(msg)
    nl = netlist_of(root, cli=cli)
    if nl is None:
        msg = "kicad-cli could not export the netlist of the project as it stands"
        raise EditError(msg)
    return root, plan(proj, p, old, new, _net_names(nl), scope, power=power,
                      allow_ground=allow_ground)


def _verify_and_write(out, root, pl, new, scope, apply, out_dir, lens, cli) -> dict:
    staged, text = pl["staged"], pl["text"]
    touched = sorted(staged)
    b, a = run_both(root, {}, staged, touched, lens, cli=cli)
    out.update(
        root=str(root), nets=[{"before": t, "after": renamed_to(t, new)} for t in pl["targets"]],
        renamed_items=[c.describe() for c in pl["group"]],
        files_changed=[f.name for f in touched],
        netlist_delta=netlist_delta(b["net"], a["net"]),
        erc_delta=_erc_delta(b["erc"], unrename_erc(a["erc"], text, new, b["erc"])),
        lex_delta={n: _lex_delta(b["score"][n], a["score"][n], lens) for n in b["score"]})
    if pl.get("power") is not None:
        out["power_swap"] = pl["power"]
    why = gate(b["net"], a["net"], pl["targets"], new, scope)
    if why is None and pl.get("power") is not None:
        why = RP.erc_gate(out["erc_delta"])
    if why:
        return {**out, "error": f"refused: {why}; nothing written"}
    out["ok"] = True
    if apply:
        if out_dir:
            d = Path(out_dir)
            d.mkdir(parents=True, exist_ok=True)
            out["written"] = []
            for f, t in staged.items():
                dest = d / f.relative_to(root.parent)
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("w", newline="", encoding="utf-8") as fh:
                    fh.write(t)
                out["written"].append(str(dest))
        else:
            out["written"] = write_all(staged, pl["originals"])
    return out


__all__ = ["SCOPES", "gate", "plan", "rename_net", "renamed_to"]
