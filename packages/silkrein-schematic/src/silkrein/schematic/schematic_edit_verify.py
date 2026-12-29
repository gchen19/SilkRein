"""Verification half of the schematic symbol-edit tools (SR-1537).

Every schematic mutation ships its signal (CLAUDE.md: ERC for schematic work):
``verify_edit`` runs the before and after sheets through the same three oracles
and returns the deltas —

* ``netlist`` — ``kicad-cli sch export netlist`` partition compare. The gate: an
  edit is written only when every pin keeps exactly the same set of partners and
  no declared net name changes (auto ``Net-(…)`` names may);
* ``erc_delta`` — ``kicad-cli sch erc`` violations added / removed, plus the
  promoted error count from ``erc_severity.erc_completeness``. Items that grade
  the machine's library tables rather than the sheet are counted apart, under
  ``erc_delta.library_config`` (SR-2616);
* ``lex_delta`` — ``score_schematic`` before vs after in one ``lens``.

Both sides run on throwaway copies of the project directory (sheets + ``.kicad_pro``
so the project's ERC severities apply and a hierarchical design is checked from
its root), so the user's files are only read.
"""
from __future__ import annotations

import hashlib
import shutil
import tempfile
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import sexpdata

_AUTO_NET_PREFIXES = ("Net-(", "unconnected-(", "/Net-(", "/unconnected-(")


# --- writing ---------------------------------------------------------------------

def _atom(v) -> str:
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        s = repr(v)
        if "e" in s or "E" in s:
            s = f"{v:.10f}".rstrip("0").rstrip(".")
        return s
    return sexpdata.dumps(v)


def _inline(node) -> str:
    if not isinstance(node, list):
        return _atom(node)
    return "(" + " ".join(_inline(c) for c in node) + ")"


def dumps_kicad(tree: list) -> str:
    """Serialize a ``sexpdata`` tree in KiCad's indented layout (tabs, one child
    list per line once a node nests two deep). Whitespace is the only thing that
    differs from KiCad's own writer, and KiCad re-reads it unchanged."""
    out: list[str] = []

    def emit(node, depth: int) -> None:
        pad = "\t" * depth
        if not isinstance(node, list):
            out.append(pad + _atom(node))
            return
        deep = any(isinstance(c, list) and any(isinstance(cc, list) for cc in c)
                   for c in node)
        flat = _inline(node)
        if not deep and len(flat) <= 100:
            out.append(pad + flat)
            return
        head = []
        i = 0
        while i < len(node) and not isinstance(node[i], list):
            head.append(_atom(node[i]))
            i += 1
        out.append(pad + "(" + " ".join(head))
        for c in node[i:]:
            emit(c, depth + 1)
        out.append(pad + ")")

    emit(tree, 0)
    return "\n".join(out) + "\n"


# --- oracles -----------------------------------------------------------------------

def _project_files(d: Path) -> list[Path]:
    return [*d.glob("*.kicad_sch"), *d.glob("*/*.kicad_sch"), *d.glob("*.kicad_pro"),
            *d.glob("*.kicad_prl"), *d.glob("sym-lib-table")]


def _project_copy(src: Path, dest: Path) -> None:
    """Copy what kicad-cli needs to open the project: every sheet one level deep,
    the ``.kicad_pro`` / ``.kicad_prl`` and the library tables."""
    d = src.parent
    for f in _project_files(d):
        rel = f.relative_to(d)
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dest / rel)


def _root_of(sch: Path) -> Path:
    pros = list(sch.parent.glob("*.kicad_pro"))
    if len(pros) == 1:
        root = sch.parent / f"{pros[0].stem}.kicad_sch"
        if root.is_file():
            return root
    return sch


def _netlist(cli, root: Path, work: Path) -> dict | None:
    from silkrein.core.schematic import parse_kicad_netlist_xml
    xml = work / "net.xml"
    res = cli.export_netlist(root, xml)
    if not res.ok or not xml.is_file():
        return None
    return parse_kicad_netlist_xml(xml)


def _groups(nl: dict) -> dict:
    out = {}
    for n in nl.get("nets", []):
        key = frozenset((str(x["ref"]), str(x["pin"])) for x in n["nodes"])
        if key:
            out[key] = n.get("name") or ""
    return out


def _declared(name: str) -> bool:
    return bool(name) and not name.startswith(_AUTO_NET_PREFIXES)


def _netlist_delta(nb: dict | None, na: dict | None) -> dict:
    if nb is None or na is None:
        return {"equivalent": False, "reason": "kicad-cli netlist export failed"}
    gb, ga = _groups(nb), _groups(na)
    lost = [{"name": gb[k], "nodes": sorted(map(list, k))} for k in gb if k not in ga]
    new = [{"name": ga[k], "nodes": sorted(map(list, k))} for k in ga if k not in gb]
    renamed = [{"before": gb[k], "after": ga[k], "nodes": sorted(map(list, k))}
               for k in gb if k in ga and gb[k] != ga[k]]
    bad_rename = [r for r in renamed if _declared(r["before"])]
    eq = not lost and not new and not bad_rename
    out = {"equivalent": eq, "nets_before": len(gb), "nets_after": len(ga),
           "lost": lost, "new": new, "renamed": renamed}
    if not eq:
        out["reason"] = (f"{len(lost)} net(s) lost, {len(new)} new, "
                         f"{len(bad_rename)} declared net(s) renamed")
    return out


def _erc_items(report) -> list[dict]:
    return [{"type": v.get("type"), "severity": v.get("severity"),
             "description": v.get("description"),
             "items": [i.get("description") for i in v.get("items") or ()],
             "sheet": sheet.get("path")}
            for sheet in (report or {}).get("sheets") or ()
            for v in sheet.get("violations") or ()]


# ERC items that grade the MACHINE's library tables, not the sheet (SR-2616):
# ``lib_symbol_issues`` fires once per placed symbol whose library the KiCad
# configuration running the check does not list (no global ``sym-lib-table`` ->
# every ``Device:`` / ``power:`` symbol), ``lib_symbol_mismatch`` compares the
# embedded symbol with whatever library version that machine has installed, and
# ``footprint_link_issues`` does the same against its ``fp-lib-table``. The same
# correct edit therefore "adds" a different number of them on different boxes
# (measured on solar_charger: ``add_part Device:R`` is net +2 with the stock
# tables, +3 without). Emitted projects already ignore them
# (``project_writer``'s ``rule_severities``); a hand-drawn one keeps its own
# severities, so they are reported apart instead of in the edit's delta.
LIBRARY_CONFIG_ERC_TYPES = frozenset(
    {"lib_symbol_issues", "lib_symbol_mismatch", "footprint_link_issues"})


def _multiset_diff(vb: list[dict], va: list[dict]) -> tuple[list[dict], list[dict]]:
    """``(added, removed)`` between two violation lists, as a multiset."""

    def key(v):
        # Not the description: KiCad embeds coordinates in some ("Label connects
        # more than one wire at 2146300, 1238250"), so an untouched violation
        # would read as removed + added. Counted as a multiset.
        return (v["type"], tuple(sorted(map(str, v["items"]))))

    cnt_b, cnt_a = Counter(map(key, vb)), Counter(map(key, va))
    extra_a, extra_b = cnt_a - cnt_b, cnt_b - cnt_a
    added, removed = [], []
    for v in va:
        if extra_a[key(v)] > 0:
            extra_a[key(v)] -= 1
            added.append(v)
    for v in vb:
        if extra_b[key(v)] > 0:
            extra_b[key(v)] -= 1
            removed.append(v)
    return added, removed


def _erc_report(cli, root: Path, work: Path) -> dict | None:
    """kicad-cli's ERC report; ``None`` when it gave none; ``{"error", "reason"}`` when the
    project cannot be read (#1061)."""
    from silkrein.core.drc import UnreadableProjectError
    try:
        return cli.erc(root, report_path=work / "erc.json").report
    except UnreadableProjectError as exc:
        return {"error": exc.code, "reason": str(exc)}


def _erc_delta(rb, ra) -> dict:
    """ERC before vs after. ``before_count`` / ``after_count`` / ``net`` /
    ``added`` / ``removed`` are the violations of the SHEET; the ones that depend
    on the machine's library tables (``LIBRARY_CONFIG_ERC_TYPES``) are reported
    under ``library_config`` and still appear, raw, in ``by_type``."""
    from silkrein.core.erc_severity import erc_completeness
    if rb is None or ra is None:
        return {"error": "kicad-cli erc failed"}
    if refused := next((r for r in (rb, ra) if "error" in r), None):
        return dict(refused)

    all_b, all_a = _erc_items(rb), _erc_items(ra)

    def split(vs):
        lib = [v for v in vs if v["type"] in LIBRARY_CONFIG_ERC_TYPES]
        return [v for v in vs if v["type"] not in LIBRARY_CONFIG_ERC_TYPES], lib

    (vb, lib_b), (va, lib_a) = split(all_b), split(all_a)
    added, removed = _multiset_diff(vb, va)
    lib_added, lib_removed = _multiset_diff(lib_b, lib_a)
    cb, ca = erc_completeness(rb), erc_completeness(ra)
    types = sorted({v["type"] for v in all_b + all_a})
    return {
        "before_count": len(vb), "after_count": len(va), "net": len(va) - len(vb),
        "errors_before": cb["errors"], "errors_after": ca["errors"],
        "net_merges_after": ca["net_merges"],
        "by_type": {t: [sum(v["type"] == t for v in all_b),
                        sum(v["type"] == t for v in all_a)] for t in types},
        "added": added,
        "removed": removed,
        "library_config": {
            "types": sorted(LIBRARY_CONFIG_ERC_TYPES),
            "before_count": len(lib_b), "after_count": len(lib_a),
            "added": lib_added, "removed": lib_removed,
        },
    }


def _viol_key(v: dict) -> tuple:
    names = tuple(sorted(str(i.get("name")) for i in v.get("items_named") or ()))
    return (v.get("kind"), names)


def _lex_delta(sb: dict, sa: dict, lens: str) -> dict:
    if not sb.get("ok") or not sa.get("ok"):
        return {"lens": lens, "error": sb.get("error") or sa.get("error")}
    lb, la = list(sb["lex"]), list(sa["lex"])

    def flat(rep):
        return [{"tier": tier, "kind": v.get("kind"), "location": v.get("location"),
                 "names": sorted(str(i.get("name")) for i in v.get("items_named") or ())}
                for tier, lst in rep["violations"].items() for v in lst]

    fb, fa = flat(sb), flat(sa)
    kb = {(v["tier"], v["kind"], tuple(v["names"])) for v in fb}
    ka = {(v["tier"], v["kind"], tuple(v["names"])) for v in fa}
    return {
        "lens": lens, "before": lb, "after": la,
        "delta": [a - b for a, b in zip(la, lb, strict=False)],
        "improved": la < lb, "regressed": la > lb,
        "added": [v for v in fa if (v["tier"], v["kind"], tuple(v["names"])) not in kb
                  and v["tier"] != "cosmetic"],
        "removed": [v for v in fb if (v["tier"], v["kind"], tuple(v["names"])) not in ka
                    and v["tier"] != "cosmetic"],
    }


# Oracle results keyed by the exact bytes kicad-cli would see (every copied file,
# the edited sheet substituted). An agent's edit loop re-checks the sheet it just
# wrote as the next edit's "before"; at seconds per ERC, that half is free on
# every edit after the first. Bounded so a long-lived server cannot grow.
_ORACLE_CACHE: dict[tuple, dict] = {}
_ORACLE_CACHE_MAX = 32
_SCORE_LOCK = threading.Lock()


def _oracle_key(sch: Path, text: str, lens: str) -> tuple:
    h = hashlib.sha256()
    d = sch.parent
    for f in sorted(_project_files(d)):
        h.update(str(f.relative_to(d)).encode())
        h.update(text.encode() if f == sch else f.read_bytes())
    return (str(sch.resolve()), lens, h.hexdigest())


def _oracles(sch: Path, text: str, lens: str, cli, work: Path) -> dict:
    """ERC report, netlist and score for ``sch`` holding ``text`` — run in a
    copy of the project under ``work``, ERC and netlist concurrently."""
    from .authoring.sch.plain_crossing import drawn_by_rule
    from .schematic_inspect import score_schematic_report
    by_rule = drawn_by_rule(sch)          # the copy has no lock to say it (#966)
    key = (*_oracle_key(sch, text, lens), by_rule)
    if key in _ORACLE_CACHE:
        return _ORACLE_CACHE[key]
    work.mkdir(parents=True, exist_ok=True)
    _project_copy(sch, work)
    target = work / sch.name
    target.write_text(text)
    root = _root_of(target)
    with ThreadPoolExecutor(max_workers=2) as ex:
        erc_f = ex.submit(_erc_report, cli, root, work)
        net_f = ex.submit(_netlist, cli, root, work)
        with _SCORE_LOCK:              # the scorer is in-process; keep it serial
            score = score_schematic_report(str(target), lens=lens, by_rule=by_rule)
        out = {"erc": erc_f.result(), "net": net_f.result(), "score": score}
    if out["erc"] is not None and out["net"] is not None:
        if len(_ORACLE_CACHE) >= _ORACLE_CACHE_MAX:
            _ORACLE_CACHE.pop(next(iter(_ORACLE_CACHE)))
        _ORACLE_CACHE[key] = out
    return out


def verify_edit(sch: Path, before_text: str, after_text: str, *, lens: str = "production",
                cli=None) -> dict:
    """``{netlist, erc_delta, lex_delta}`` for replacing ``sch``'s text. The two
    sides run concurrently."""
    from silkrein.core.cli import KiCadCli
    cli = cli or KiCadCli()
    sch = Path(sch)
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_symedit_") as td, \
            ThreadPoolExecutor(max_workers=2) as ex:
        bf = ex.submit(_oracles, sch, before_text, lens, cli, Path(td) / "before")
        af = ex.submit(_oracles, sch, after_text, lens, cli, Path(td) / "after")
        b, a = bf.result(), af.result()
    return {
        "netlist": _netlist_delta(b["net"], a["net"]),
        "erc_delta": _erc_delta(b["erc"], a["erc"]),
        "lex_delta": _lex_delta(b["score"], a["score"], lens),
    }
