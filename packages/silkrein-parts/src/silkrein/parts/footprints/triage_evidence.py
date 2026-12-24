"""#720 — how well two parts' figures can be compared.

A value that is not given at the project's operating point may look better than the part is:
an offset at 25 °C beside one from -40 to 125 °C, a loss without its switching part beside a
measured one. A ranking puts such a value after one that does not flatter its part, and only
then goes by size. A condition that is merely another one (an offset at 5 V for a 3.3 V
supply) moves no value back: nobody can say which way it counts.
"""
from __future__ import annotations

#: What an estimate from RDS(on) says of itself.
PART_OF_LOSS = "it is an estimate that leaves out part of the loss"


def given_elsewhere(pri: str, entry: dict) -> bool:
    """Is the field's value not given at the project's operating point? Then it
    ranks after those that are: 50 mV at 10 mA is no better than 200 mV at the
    300 mA the project draws (#590)."""
    source = entry.get("field_sources", {}).get(pri, {})
    return not source.get("operating_point", {}).get("shown", True)


def _point(pri: str, entry: dict) -> dict:
    return entry.get("field_sources", {}).get(pri, {}).get("operating_point", {})


def evidence(pri: str, entry: dict) -> int:
    """How far the field's value can be trusted beside another part's; less is better.

    0: it is given at the operating point. 1: it is not, but nothing says that it looks
    better for it. Then one more for each condition that may flatter it, so that an offset
    of 5 uV at 25 °C does not come before 7.5 uV over the project's whole range, nor a loss
    with a part left out before a measured one (#720)."""
    return 1 + len(_point(pri, entry).get("optimistic", ())) if given_elsewhere(pri, entry) else 0


def flattered_by(pri: str, entry: dict) -> str:
    """What may make the value look better than it is, in words."""
    easy = _point(pri, entry).get("optimistic", ())
    if PART_OF_LOSS in easy:
        return PART_OF_LOSS
    return f"the {' and the '.join(easy)} it is given for may flatter it" if easy else ""


def unlike(pri: str, a: dict, b: dict) -> str:
    """What to add where two values are compared that are not given under like conditions."""
    if not (given_elsewhere(pri, a) and given_elsewhere(pri, b)):
        return ""
    ours, theirs = (_point(pri, e) for e in (a, b))
    if PART_OF_LOSS in ours.get("optimistic", ()) and PART_OF_LOSS in theirs.get("optimistic", ()):
        return f"; for both {PART_OF_LOSS}"
    return "" if set(ours.get("why", ())) == set(theirs.get("why", ())) else \
        "; neither is given at the operating point, and their conditions differ"
