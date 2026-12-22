"""Comparing a field in words with what a constraint names (#591).

A distributor's text is a list of its own fixed words ("CMOS, Rail-to-Rail"), and one
that is not in the list is another kind of part. A datasheet says it in a sentence, so
two texts that differ may mean the same: then the check is *marginal*, never a fail."""
from __future__ import annotations

import re

#: The answers a quantity in words can have. Another text is not one of them, so it
#: neither passes nor rules the part out.
_KINDS = {
    "channel_type": {"n-channel", "p-channel"},
    "shielding": {"shielded", "semi-shielded", "unshielded"},
    "reference_type": {"series", "shunt"},
}
_FORCED_PWM = re.compile(r"\b(?:forced[- ](?:pwm|ccm|continuous)|fpwm|fccm)\b", re.IGNORECASE)
_PFM = re.compile(r"\bpfm\b|\bpower[- ]?sav|\bpulse[- ]skip|\beco-?mode\b|\bburst\b",
                  re.IGNORECASE)
_PWM = re.compile(r"\bpwm\b", re.IGNORECASE)
_DENIED = re.compile(r"\b(?:no|not|non|without|never)\b", re.IGNORECASE)


def _light_load(text: str) -> set[str]:
    """What a converter can do at light load: ``"PFM/PWM"`` saves power by itself,
    ``"PFM or forced PWM"`` does as it is set. Empty when the text does not tell."""
    if _DENIED.search(text):
        return set()
    return {name for name, said in (("pfm", _PFM), ("forced pwm", _FORCED_PWM))
            if said.search(text)}


def _differs(field: str, wanted: str, actual: str) -> bool | None:
    """Is a text that is not ``wanted`` word for word another one in meaning? ``None``
    when that cannot be told."""
    if field == "light_load_mode":
        want, have = _light_load(wanted), _light_load(actual)
        if want and want <= have:
            return False
        # "PFM/PWM" does not say whether the part can be held in PWM
        return True if want and have and not _PWM.search(_FORCED_PWM.sub("", actual)) else None
    kinds = _KINDS.get(field)
    return None if kinds and not {wanted, actual} <= kinds else True


def text_matches(field: str, allowed: list[str], actual: str) -> bool | None:
    """Does ``actual`` say one of ``allowed``? Any entry of a list ("SPI, DSP") may.
    ``None``: they differ, and may mean the same."""
    actual = actual.strip().lower()
    wanted = [a.strip().lower() for a in allowed]
    parts = {p.strip() for p in actual.split(",") if p.strip()}
    if actual in wanted or parts & set(wanted):
        return True
    if field == "light_load_mode":
        parts = {actual}
    verdicts = {_differs(field, w, p) for w in wanted for p in parts}
    return True if False in verdicts else None if None in verdicts else False
