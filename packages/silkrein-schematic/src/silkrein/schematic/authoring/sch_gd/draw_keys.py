"""The keys the spec ``draw`` grammar accepts, per entry kind (SR-2138).

Every reader of a ``draw`` entry (``user_place`` for ``place`` entries,
``layer2_templates/user_pose`` for ``anchor``/``chain`` entries and their
steps) looks keys up with ``.get``, so a key outside the grammar used to be
dropped without a word: ``{"place": "J1", ..., "offset_mm": [0, 25.4]}`` posed
J1 WITHOUT the offset and the draw report was clean — a wrong sheet with a
clean report, the one outcome the SR-1852 contract ("declines are loud, never
partial") rules out. An entry or step carrying a key that is not here now
declines, and the reason names the unknown key(s) and the accepted set, the
way ``sch_gd_levers`` refuses an unknown lever name (SR-1438).

The tables are the grammar of ``docs/draw_grammar.md``; a new key is added
here in the same change that teaches a reader to use it.
"""
from __future__ import annotations

#: a ``place`` entry (SR-1556, SR-1565).
PLACE_KEYS = frozenset({
    "place", "relative_to", "side", "gap_mm", "align", "rotation", "mirror",
    "carry", "override"})

#: an ``anchor``/``chain`` entry (SR-693, SR-1205, SR-1211, SR-1237).
CHAIN_ENTRY_KEYS = frozenset({
    "anchor", "chain", "override", "mirror", "face", "captions"})

#: a ``rail`` entry (#442) — draws one net through parts that already stand.
RAIL_KEYS = frozenset({"rail", "axis", "at_mm"})

#: per chain step, keyed by its verb (SR-693, SR-1207, SR-1237). A step's verb is
#: the first of these present, in this order — the order the walker reads.
STEP_KEYS: dict[str, frozenset[str]] = {
    "label": frozenset({"label", "mirror"}),
    "branch": frozenset({"branch", "mirror"}),
    "to": frozenset({"to", "mirror", "corner", "jog_mm"}),
    "series": frozenset({"series", "gap_mm", "mirror"}),
    "shunt_down": frozenset({"shunt_down", "drop_mm", "mirror"}),
    "shunt_up": frozenset({"shunt_up", "drop_mm", "mirror"}),
    "gap_mm": frozenset({"gap_mm"}),
}

#: keys the pipeline itself writes onto an entry (never the author's):
#: ``_declined`` stubs a ``place`` that a later stage declined (SR-1556, SR-1821,
#: SR-1862).
_INTERNAL_KEYS = frozenset({"_declined", "_clear"})


def _unknown(obj: dict, accepted: frozenset[str]) -> list[str]:
    return sorted(str(k) for k in obj
                  if k not in accepted and k not in _INTERNAL_KEYS)


def place_keys_error(entry: dict) -> str | None:
    """The decline reason for a ``place`` entry carrying a key outside the
    grammar, or ``None``."""
    bad = _unknown(entry, PLACE_KEYS)
    if not bad:
        return None
    return (f"unknown key(s) {bad} on a 'place' entry; valid: "
            f"{sorted(PLACE_KEYS)}")


def chain_entry_keys_error(entry: dict) -> str | None:
    """The decline reason for an ``anchor``/``chain`` entry — or any step of
    its chain, through ``branch`` sub-chains — carrying a key outside the
    grammar, or ``None``."""
    bad = _unknown(entry, CHAIN_ENTRY_KEYS)
    if bad:
        return (f"unknown key(s) {bad} on an 'anchor'/'chain' entry; valid: "
                f"{sorted(CHAIN_ENTRY_KEYS)}")
    return chain_steps_keys_error(entry.get("chain"))


def chain_steps_keys_error(chain, where: str = "chain") -> str | None:
    """The first step of ``chain`` (recursing into ``branch``) that carries a
    key outside its verb's set, as a decline reason, or ``None``. Non-dict
    steps and non-list chains are left to the walker's own shape errors."""
    if not isinstance(chain, list):
        return None
    for n, step in enumerate(chain):
        if not isinstance(step, dict):
            continue
        here = f"{where}[{n}]"
        verb = next((v for v in STEP_KEYS if v in step), None)
        if verb is None:
            return (f"{here}: unknown chain step key(s) {_unknown(step, frozenset())}; "
                    f"a step is one of {sorted(STEP_KEYS)}")
        bad = _unknown(step, STEP_KEYS[verb])
        if bad:
            return (f"{here}: unknown key(s) {bad} on a '{verb}' step; valid: "
                    f"{sorted(STEP_KEYS[verb])}")
        if verb == "branch" and isinstance(step["branch"], list):
            for b, sub in enumerate(step["branch"]):
                err = chain_steps_keys_error(sub, f"{here}.branch[{b}]")
                if err:
                    return err
    return None
