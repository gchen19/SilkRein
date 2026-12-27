"""Oracles, gate and all-or-nothing write for a MULTI-FILE schematic edit (SR-2603).

``schematic_edit_verify._oracles`` substitutes one sheet's text in a copy of the
project. A rename rewrites every sheet that carries the name, so here the copy
takes a ``{sheet: text}`` map; the cache and the kicad-cli calls are the same.
"""
from __future__ import annotations

import copy
import hashlib
import os
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import schematic_edit_verify as V


def _key(root: Path, subs: dict[Path, str], lens: str, touched: tuple) -> tuple:
    h = hashlib.sha256()
    d = root.parent
    for f in sorted(V._project_files(d)):
        rf = f.resolve()
        h.update(str(f.relative_to(d)).encode())
        h.update(subs[rf].encode() if rf in subs else f.read_bytes())
    return ("multi", str(root.resolve()), lens, touched, h.hexdigest())


def netlist_of(root: Path, subs: dict[Path, str] | None = None, cli=None) -> dict | None:
    """kicad-cli's parsed netlist of the project with ``subs`` substituted."""
    from silkrein.core.cli import KiCadCli
    cli = cli or KiCadCli()
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_rename_nl_") as td:
        work = Path(td)
        target = _stage(root, subs or {}, work)
        return V._netlist(cli, target, work)


def _stage(root: Path, subs: dict[Path, str], work: Path) -> Path:
    V._project_copy(root, work)
    d = root.parent.resolve()
    for p, text in subs.items():
        dest = work / Path(p).resolve().relative_to(d)
        with dest.open("w", newline="", encoding="utf-8") as f:
            f.write(text)
    return work / root.name


def oracles(root: Path, subs: dict[Path, str], touched: list[Path], lens: str,
            cli, work: Path) -> dict:
    """``{erc, net, score{sheet name: report}}`` for the project with ``subs``."""
    from .authoring.sch.plain_crossing import drawn_by_rule
    from .schematic_inspect import score_schematic_report
    root = Path(root).resolve()
    by_rule = {p: drawn_by_rule(p) for p in touched}      # the copy has no locks (#966)
    key = _key(root, subs, lens, tuple((p.name, by_rule[p]) for p in touched))
    if key in V._ORACLE_CACHE:
        return V._ORACLE_CACHE[key]
    work.mkdir(parents=True, exist_ok=True)
    target = _stage(root, subs, work)
    d = root.parent
    with ThreadPoolExecutor(max_workers=2) as ex:
        erc_f = ex.submit(cli.erc, target, report_path=work / "erc.json")
        net_f = ex.submit(V._netlist, cli, target, work)
        score = {}
        with V._SCORE_LOCK:
            for p in touched:
                score[p.name] = score_schematic_report(
                    str(work / p.resolve().relative_to(d.resolve())), lens=lens,
                    by_rule=by_rule[p])
        out = {"erc": erc_f.result().report, "net": net_f.result(), "score": score}
    if out["erc"] is not None and out["net"] is not None:
        if len(V._ORACLE_CACHE) >= V._ORACLE_CACHE_MAX:
            V._ORACLE_CACHE.pop(next(iter(V._ORACLE_CACHE)))
        V._ORACLE_CACHE[key] = out
    return out


def run_both(root: Path, before: dict[Path, str], after: dict[Path, str],
             touched: list[Path], lens: str, cli=None) -> tuple[dict, dict]:
    from silkrein.core.cli import KiCadCli
    cli = cli or KiCadCli()
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_rename_") as td, \
            ThreadPoolExecutor(max_workers=2) as ex:
        bf = ex.submit(oracles, root, before, touched, lens, cli, Path(td) / "before")
        af = ex.submit(oracles, root, after, touched, lens, cli, Path(td) / "after")
        return bf.result(), af.result()


def _viol_sig(v: dict) -> tuple:
    return (v.get("type"), tuple(str(it.get("description")) for it in v.get("items") or ()))


def unrename_erc(report: dict | None, old: str, new: str,
                 before: dict | None = None) -> dict | None:
    """The after-ERC with the new label text read back as the old one, so a
    violation that merely carries the renamed label ("Global Label 'X'") pairs
    with its before-self instead of reading as one removed + one added.

    With ``before``, a violation that already pairs with a before-violation as
    it stands is left alone: an unrelated item that happens to carry the NEW
    name (a dangling ``GND`` label on another net, when ``GNDD`` is renamed
    back to ``GND``) must not be read back as the old one (SR-2659)."""
    if report is None:
        return None
    rep = copy.deepcopy(report)
    pool = Counter(_viol_sig(v) for s in (before or {}).get("sheets") or ()
                   for v in s.get("violations") or ()) if before is not None else None
    for sheet in rep.get("sheets") or ():
        for v in sheet.get("violations") or ():
            if pool is not None and pool[_viol_sig(v)] > 0:
                pool[_viol_sig(v)] -= 1
                continue
            for it in v.get("items") or ():
                if isinstance(it.get("description"), str):
                    it["description"] = it["description"].replace(f"'{new}'", f"'{old}'")
    return rep


def write_all(staged: dict[Path, str], originals: dict[Path, str]) -> list[str]:
    """Write every staged file or none: each goes to a temp file beside it first,
    then all are swapped in; a failure mid-swap puts the originals back."""
    tmps: dict[Path, Path] = {}
    try:
        for p, text in staged.items():
            t = p.with_name(f".{p.name}.rename_net.tmp")
            with t.open("w", newline="", encoding="utf-8") as f:
                f.write(text)
            tmps[p] = t
        done: list[Path] = []
        try:
            for p, t in tmps.items():
                os.replace(t, p)
                done.append(p)
        except OSError:
            for p in done:
                with p.open("w", newline="", encoding="utf-8") as f:
                    f.write(originals[p])
            raise
    finally:
        for t in tmps.values():
            if t.exists():
                t.unlink()
    return [str(p) for p in staged]


__all__ = ["netlist_of", "oracles", "run_both", "unrename_erc", "write_all"]
