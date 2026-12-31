"""The spec blocks that only the board is laid out from, on the slice of the spec for one sheet.

``placement_prefs`` names parts and ``isolation`` names domains of the whole circuit. No sheet is
drawn from either, but each slice is parsed like a spec, and the parse refuses a name it does not
know (#1233). So a slice keeps what is true of its own parts, and the board, which is laid out from
the whole spec, loses nothing. What the whole spec does not have either, or has in a wrong form,
stays for the parse to refuse.
"""
from __future__ import annotations


def board_blocks_on_sheet(spec: dict, parts: list[dict], nets: list[dict]) -> dict:
    """``{key: block}`` for the two blocks where ``spec`` has them, narrowed to the ``parts`` and
    ``nets`` of one sheet."""
    everywhere = spec.get("parts", []), spec.get("nets", [])
    out = {}
    if isinstance(prefs := spec.get("placement_prefs"), dict):
        refs = _refs(everywhere[0])
        out["placement_prefs"] = _prefs_on_sheet(prefs, refs, refs - _refs(parts))
    if isinstance(isolation := spec.get("isolation"), dict):
        domains = _domains(*everywhere)
        out["isolation"] = _pairs_on_sheet(isolation, domains, domains - _domains(parts, nets))
    return out


def _refs(parts: list[dict]) -> set[str]:
    return {str(p.get("ref")) for p in parts}


def _domains(parts: list[dict], nets: list[dict]) -> set[str]:
    return {str(d) for e in (*parts, *nets) if (d := e.get("isolation_domain")) is not None}


def _prefs_on_sheet(prefs: dict, refs: set[str], away: set[str]) -> dict:
    """The lists of parts without the ones that are ``away``. A ``keep_together`` group of which
    fewer than two parts are left says nothing here, and goes."""
    out = dict(prefs)
    if isinstance(edge := prefs.get("edge_connectors"), list):
        out["edge_connectors"] = [r for r in edge if str(r) not in away]
    if isinstance(groups := prefs.get("keep_together"), list):
        out["keep_together"] = kept = []
        for group in groups:
            named = {str(r) for r in group} if isinstance(group, (list, tuple)) else set()
            if not named & away or named - refs:      # all here, or one the parse has to refuse
                kept.append(group)
            elif len(here := [r for r in group if str(r) not in away]) > 1:
                kept.append(here)
    return out


def _pairs_on_sheet(isolation: dict, domains: set[str], away: set[str]) -> dict:
    """The domain pairs without those of which a domain is ``away``."""
    def goes(pair) -> bool:
        named = ({str(pair.get("domain_a")), str(pair.get("domain_b"))}
                 if isinstance(pair, dict) else set())
        return bool(named & away) and named <= domains

    pairs = isolation.get("pairs")
    if not isinstance(pairs, list):
        return isolation
    return {**isolation, "pairs": [p for p in pairs if not goes(p)]}
