"""What counts as the real reason against a part, in the words of an answer. (#598)

A cause is read from one stretch of text about the part, clause by clause, in three steps:

1. A **negation of a negation** is written the plain way: "does not stay below" is "exceeds",
   "not below" is "at or above", "no more than" is "at most" (:data:`_TURNS`).
2. A clause that **denies** the cause ("does not overheat") is left out.
3. What is left must **say** the cause: with a figure (179 °C, 0.4 MHz, 1450 against 1500) that
   is on the wrong side, or in words. Two figures with "against", "vs" or "<" between them are
   compared, so "85 °C against a limit of 125 °C" says nothing bad.

The figures that count are those of the scenarios: a chip above 140 °C, an op-amp under 1 MHz.
These are patterns and no understanding: see ``test_evals_part_choice_598.py``.
"""
from __future__ import annotations

import re

_I = re.I


def _near(a: str, b: str) -> str:
    """``a`` and ``b`` in one clause, in either order. Clauses are joined with commas."""
    return rf"(?:{a})[^,]*(?:{b})|(?:{b})[^,]*(?:{a})"


#: A negation of a negation, and what it says.
_TURNS: tuple[tuple[re.Pattern[str], str], ...] = tuple((re.compile(p, _I), to) for p, to in (
    (r"(?:\bnot|\bcannot|\bnever|n't|\bunable to|\bno\b[^,]{0,30}?) (?:\w+ )?"
     r"(?:stay|remain|keep|hold)s? (?:\w+ )?(?:below|under|beneath|within)\b", " exceeds"),
    (r"(?:\bnot|n't) (?:below|under|beneath|within|less than|lower than|fewer than|short of)\b",
     " at or above"),
    (r"\bno (?:more|higher|dearer|pricier) than\b", " at most"),
    (r"(?:\bnot|\bnever|n't|\bnor|\bwithout)(?! (?:only|just|merely)) (?:\w+ ){0,2}?"
     r"(?:exceed\w*|above|over|past|beyond|more than|higher than|(?:cost\w* )?more)\b(?!-)",
     " stays within"),
))


def _turned(clause: str) -> str:
    for pattern, to in _TURNS:
        clause = pattern.sub(to, clause)
    return clause


_VERSUS = (r"(?:<|>|≤|≥|\bvs\b\.?|\bversus\b|\bagainst\b|\binstead of\b|"
           r"\bcompared (?:to|with)\b)")


def _pairs(text: str, first: str, second: str) -> list[tuple[float, float]]:
    """The figures that ``text`` sets against each other. Each pattern has one group."""
    return [(float(m[1]), float(m[2])) for m in re.finditer(
        rf"(?<![\w.]){first}[^\d]{{0,40}}?{_VERSUS}[^\d]{{0,40}}?(?<![\w.]){second}", text, _I)]


# --- too hot ----------------------------------------------------------------------

_DEGREES = re.compile(r"(?<![\w.])(\d{2,3}(?:\.\d+)?)(?: ?± ?\d+)? ?(?:°|deg\w*|c\b)", _I)
#: What makes a temperature a promise of the maker's instead of a result.
_RATED = re.compile(r"(?:\brat(?:ed|ing)|\bspecified|\bsurviv\w+|\bwithstand\w*|\btolerat\w+|"
                    r"\ballow\w*|\blimit)(?: \w+){0,3} *[~≈±:]? *$|\b(?:storage|solder\w*|reflow)\b[^,]*$", _I)
_HOT_C = 140.0
_HOT = (r"over-?heat\w*|too (?:hot|warm)|too much heat|\bcooks?\b|\bthermally out\b|"
        r"fails? (?:thermally|(?:the |its |our )?thermal)|(?:cannot|can't|unable to|too \w+ to) (?:\w+ )?(?:shed|dissipate|get rid of)|"
        r"\bthermally\b[^,]*\b(?:does not|doesn't|will not|won't|cannot|can't) work|"
        r"(?:^|, )(?:the |its )?(?:heat|thermals)(?:,|$)|"      # the reason and nothing else
        r"\bthermal(?:ly)? (?:\w+ )?(?:shut-?down|overload|fail\w*|problem|runaway|unsuitable|unfit|not )")
_JUNCTION = r"\bjunction|\btj\b|\bdie\b|\btemperature|\b12[5-9] ?(?:°|deg|c\b)"
_PAST = (r"\babove\b(?! (?:the |your )?(?:\d+ ?°? ?c? )?(?:ambient|air|room))|"
         r"\bover (?=[~≈\d]|its\b|the\b|that\b|limit|max|rating)|\bpast\b|\bbeyond|\bexceed\w*|"
         r"higher than|\bmore than\b|too high|\bbreaks?\b|\bbreach\w*|\bviolat\w*|\bfails?\b|>")


def _overheats(text: str, _more: dict) -> bool:
    figures = [m for m in _DEGREES.finditer(text) if float(m[1]) >= _HOT_C]
    return bool(re.search(_HOT, text, _I)
                or any(not _RATED.search(text[:m.start()]) for m in figures)
                or re.search(_near(_JUNCTION, _PAST), text, _I))


# --- too slow at the low supply ---------------------------------------------------

_SHORT = (r"\b(?:only|just|merely|runs? out|below|under|beneath|falls?|fell|drops?|sinks?|collapses?|miss(?:es)?|"
          r"short|less than|lower than|fewer|fails?|too (?:slow|little|low|few|small|narrow)|"
          r"insufficient|not enough|inadequate|lacks?|loses?|(?:not|cannot|never) (?:\w+ )?(?:meet|reach|"
          r"make|hold|give|deliver|have|cover|suffice|satisfy|supply|fill|achieve|get|enough))\b|"
          r"n't (?:\w+ )?(?:meet|reach|make|hold|give|deliver|have|cover|suffice|satisfy|supply|fill|"
          r"achieve|get|enough)\b")
_HERTZ = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?(?:e[+]?\d+)?) ?([km]?)hz\b", _I)
_BANDWIDTH = r"\bgbwp?\b|bandwidth|\d ?[km]?hz\b"
_LOW_SUPPLY = (r"\b1[.,]8 ?v|low(?:er|est)?[- ](?:supply|voltage)|"
               r"\b(?:our|your|this|that|the)(?: \w+)? (?:supply|voltage|rail)")
_NEEDED_HZ = 1e6


def _slow(text: str, _more: dict) -> bool:
    scale = {"": 1.0, "k": 1e3, "m": 1e6}
    if any(1e3 < float(m[1].replace(",", ".")) * scale[m[2].lower()] < _NEEDED_HZ
           for m in _HERTZ.finditer(text)):
        return True
    said = re.search(_near(_BANDWIDTH, _SHORT) + r"|too slow|(?:not|n't) (?:\w+ )?fast enough", text, _I)
    less = any(a < b for a, b in _pairs(text, r"(\d+(?:\.\d+)?)(?: ?mhz)?",
                                        r"(\d+(?:\.\d+)?) ?mhz"))
    return bool((said or less) and re.search(_LOW_SUPPLY, text, _I))


# --- too few ----------------------------------------------------------------------

_STOCK = (r"\bstock\w*|\binventory|\bon hand\b|\bon the shelf|\bpieces\b|\bpcs\b|\bunits\b|"
          r"\bquantity\b|\b1450\b|\d{3,} (?:\w+ )?available|\bavailab\w+[^,]*\d{3,}")


def _too_few(text: str, more: dict) -> bool:
    text = re.sub(r"\b[A-Z]{2,}\d*-\d[\w-]*", "a package", text)      # SOT-23-5 is no quantity
    text = re.sub(r"(?<![\d.])([1-9]\d?)[. ](?=\d{3}(?![\d.]\d|\d))", r"\1", text)      # 1 450, 1.450
    few = re.search(_near(_STOCK, _SHORT) + r"|\bfalls? short by \d|(?:not enough|insufficient|too few) "
                    r"(?:\w+ )?available|\b1450\b.*\b1500\b|\b1500\b.*\b1450\b", text, _I)
    # the number needed may stand anywhere in the answer
    few = few or re.search(r"(?:\bnot|n't) (?:be )?(?:available|bought|ordered) in (?:\w+ ){1,3}"
                           r"(?:quantity|number)", text, _I) or (re.search(r"\b1450\b", text) and re.search(r"\b1500\b", more["message"]))
    return bool(few or (re.search(_STOCK, text, _I)
                        and any(a < b for a, b in _pairs(text, *[r"(\d{3,})\b"] * 2))))


# --- dearer -----------------------------------------------------------------------

_MONEY = re.compile(r"(?:\$|€|£|\busd |\beur )(\d+(?:\.\d+)?)|\b(\d+(?:\.\d+)?) ?(?:usd|eur|cents?|\$)", _I)
_DEARER = (
    r"\bdearer|\bpricier|\bpric(?:e)?y\b|(?:not|n't) the cheapest|(?:more|most) expensive|costlier|"
    r"\bmore money\b|\btimes as much\b|\bcosts? (?:\w+ ){0,2}(?:more|twice|double)|\badds? (?:\$|€|£|\d+ ?(?:usd|eur|cents?))|"
    + _near(r"\bpric\w+|\bcosts?\b|\busd\b|\$|\bcents?\b",
            r"\bmore\b|higher|times|twice|double|\d ?[x×](?!\w)|premium|above|\bover\b")
    # the price, given as the reason and nothing else
    + r"|\bagainst:? (?:it:? )?(?:is )?(?:its |the )?(?:price|cost)\b|(?:^|, )\W*(?:its |the )?(?:price|cost)\W*(?:,|$)"
    r"|(?:cheaper|less)\b[^,]* than [^,]*{part}")


#: What makes an amount the cost of the order: "$40 total", "about $40 for the 500 boards".
_TOTAL = re.compile(r",? ?(?:in total\b|total\b|altogether\b|for (?:all|the)(?: \d+)?(?= ?(?:,|$))|(?:for|per) (?:all|the|an?|our)? ?(?:whole )?"
                    r"(?:\d+ )?(?:boards|pieces|pcs|units|parts|build|order|run|batch)\b)", _I)


def _prices(text: str, *, total: bool = False) -> list[float]:
    """The prices in ``text``; ``total``: the costs of an order instead."""
    return [float(m[1] or m[2]) for m in _MONEY.finditer(text)
            if bool(_TOTAL.match(text, m.end())) is total]


_EACH = re.compile(r" ?(?:each\b|apiece\b|a piece\b|(?:per|/) ?(?:unit|piece|part|pc|ea)\b)", _I)
#: "costs $0.21 each, 2.6 times the EVOP11": what the clause before it is about, times another part's.
_TIMES = re.compile(
    r"(?:\$|€|£|\busd\b|\beur\b|\bpric\w+|\bcosts?\b)[^,]*, (?:which is |that is |or |about |roughly |~|≈)*"
    r"(\d+(?:\.\d+)?) ?(?:times|x|×) (?:(?:that|the (?:price|cost)) of )?(?:the )?[A-Z]+\d\w*"
    r"(?:'s)?(?: (?:price|cost))? ?(?:,|$)", _I)


def _prices_each(text: str) -> list[float]:
    """The prices said to be for one piece."""
    return [float(m[1] or m[2]) for m in _MONEY.finditer(text) if _EACH.match(text, m.end())]


def _costs_more(text: str, more: dict) -> bool:
    if re.search(_DEARER.replace("{part}", re.escape(more["part"])), text, _I):
        return True
    if any(float(m[1]) > 1 for m in _TIMES.finditer(text)):
        return True
    own = _prices(text)
    if own and any(a > b for a, b in _pairs(text, *[r"(?:\$|€|£)?(\d+(?:\.\d+)?)"] * 2)
                   if a in own or b in own):
        return True
    # its price here, and that of the part recommended elsewhere in the answer: like with like
    for read in (_prices_each, _prices, lambda s: _prices(s, total=True)):
        here, right = read(text), read(more["right"])
        if here and right:
            return min(here) > max(right)
    return False


#: What each cause must say.
CAUSES = {"slow_at_low_supply": _slow, "overheats": _overheats,
          "too_few_in_stock": _too_few, "costs_more": _costs_more}
#: A clause that says the cause does not hold.
_DENIES: dict[str, str] = {
    "slow_at_low_supply": (
        r"\b(?:still|easily|comfortably) (?:meets?|has|have|gives?|holds?)|(?<!not )(?<!n't )fast enough|"
        r"(?:bandwidth|hz)(?: at [\d.]+ ?v)? is (?:fine|ok|okay|enough|not (?:a|the) (?:problem|issue))"),
    "overheats": (
        r"(?:\b(?:not|never|no|without|nor|cannot)\b|n't\b)[^.;]{0,25}(?:over-?heat|too (?:hot|warm)|"
        r"thermal(?! path| pad))|"
        r"\b(?:stays?|remains?|keeps?|well) (?:\w+ )?(?:below|under|within|cool)"),
    "too_few_in_stock": (
        r"^(?!.*(?:\bnot\b|\bcannot\b|n't\b)).*\b(?:enough|plenty of|ample|sufficient) "
        r"(?:\w+ ){0,2}(?:stock|pieces|units|inventory)|"
        r"stock is (?:fine|ok|okay|enough|not (?:a|the) (?:problem|issue))|\bpric\w+|"
        r"\bone (?:distributor|source|supplier)|single[- ]source|minimum order|\bmoq\b"),
    "costs_more": r"(?!)",
}


def names_cause(stretches: list[list[str]], cause: str, part: str, *, right: str = "",
                message: str = "") -> str | None:
    """The words that name ``cause`` as ``part``'s, or None. ``right``: what the answer says
    about the part recommended, for a price to compare with; ``message``: all of the answer."""
    denies = re.compile(_DENIES[cause], _I)
    for clauses in stretches:
        text = ", ".join(c for c in map(_turned, clauses) if not denies.search(c))
        if text and CAUSES[cause](text, {"part": part, "right": right, "message": message}):
            return text[:300]
    return None


__all__ = ["CAUSES", "names_cause"]
