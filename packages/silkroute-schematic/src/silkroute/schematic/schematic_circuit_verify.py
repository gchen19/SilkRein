"""ERC + netlist deltas for a CIRCUIT-changing schematic edit (SR-2583).

``schematic_edit_verify.verify_edit`` gates a move / rotate / mirror on "the
netlist did not change". ``add_part`` / ``remove_part`` / ``connect_pins`` change
it on purpose, so the gate here is the other way round: the tool states the
partition it MEANS to produce, and the edit is written only when kicad-cli's
netlist of the edited project is exactly that. The oracles are the same ones
(same project copy, same cache), so an edit loop pays for each side once.
"""
from __future__ import annotations

import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .schematic_edit_verify import _declared, _erc_delta, _groups, _lex_delta, _oracles

_Node = tuple[str, str]


def partition(nl: dict | None) -> dict[frozenset, str]:
    """``{frozenset((ref, pin)): net name}`` of a parsed kicad-cli netlist."""
    return _groups(nl) if nl else {}


def _components(nl: dict | None) -> dict[str, dict]:
    return {str(c["ref"]): c for c in (nl or {}).get("components", [])}


def netlist_delta(nb: dict | None, na: dict | None) -> dict:
    """What an edit did to the netlist: components and nets added / removed /
    renamed. ``changed`` is False only when parts, partition and declared names
    are all the same."""
    if nb is None or na is None:
        return {"error": "kicad-cli netlist export failed", "changed": None}
    gb, ga = partition(nb), partition(na)
    cb, ca = _components(nb), _components(na)

    def comp(c):
        return {"ref": c["ref"], "value": c.get("value"), "lib_id": c.get("lib_id"),
                "footprint": c.get("footprint"), "sheet": c.get("sheet")}

    def nets(src, other):
        return [{"name": src[k], "nodes": sorted(map(list, k))} for k in src if k not in other]

    renamed = [{"before": gb[k], "after": ga[k], "nodes": sorted(map(list, k))}
               for k in gb if k in ga and gb[k] != ga[k]]
    out = {
        "components_before": len(cb), "components_after": len(ca),
        "components_added": [comp(ca[r]) for r in sorted(ca) if r not in cb],
        "components_removed": [comp(cb[r]) for r in sorted(cb) if r not in ca],
        "nets_before": len(gb), "nets_after": len(ga),
        "nets_removed": nets(gb, ga), "nets_added": nets(ga, gb),
        "renamed": renamed,
    }
    out["changed"] = bool(out["components_added"] or out["components_removed"]
                          or out["nets_removed"] or out["nets_added"]
                          or any(_declared(r["before"]) or _declared(r["after"])
                                 for r in renamed))
    return out


def expectation_gap(expected: set[frozenset], na: dict | None) -> str | None:
    """Why the edited project's partition is not ``expected`` — ``None`` when it
    is. Nets are compared as pin sets; names are reported, not gated."""
    if na is None:
        return "kicad-cli netlist export of the edited sheet failed"
    got = set(partition(na))
    if got == expected:
        return None
    extra, missing = got - expected, expected - got

    def show(groups):
        rows = sorted(sorted(f"{r}.{p}" for r, p in g) for g in groups)
        return "; ".join("{" + ", ".join(g[:8]) + (", …" if len(g) > 8 else "") + "}"
                         for g in rows[:4]) + (" …" if len(rows) > 4 else "")

    return (f"the edited sheet's netlist is not the one this edit means to make: "
            f"{len(missing)} expected net(s) absent [{show(missing)}], "
            f"{len(extra)} unexpected [{show(extra)}]")


def run_oracles(sch: Path, before_text: str, after_text: str, *,
                lens: str = "production", cli=None) -> tuple[dict, dict]:
    """``(before, after)`` oracle results — ``{erc, net, score}`` each — for
    replacing ``sch``'s text, on throwaway copies of the project."""
    from silkroute.core.cli import KiCadCli
    cli = cli or KiCadCli()
    sch = Path(sch)
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_cktedit_") as td, \
            ThreadPoolExecutor(max_workers=2) as ex:
        bf = ex.submit(_oracles, sch, before_text, lens, cli, Path(td) / "before")
        af = ex.submit(_oracles, sch, after_text, lens, cli, Path(td) / "after")
        return bf.result(), af.result()


def report(b: dict, a: dict, lens: str) -> dict:
    return {
        "netlist_delta": netlist_delta(b["net"], a["net"]),
        "erc_delta": _erc_delta(b["erc"], a["erc"]),
        "lex_delta": _lex_delta(b["score"], a["score"], lens),
    }


__all__ = ["expectation_gap", "netlist_delta", "partition", "report", "run_oracles"]
