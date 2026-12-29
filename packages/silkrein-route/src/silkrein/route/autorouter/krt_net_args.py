"""Net names on a KRT command line, when one starts with a dash.

KRT's net options are argparse ``nargs="+"`` lists, and argparse takes ``-SOLAR``
or ``-12V`` for an option: the script exits with status 2 and routes nothing, for
the whole call and not only for that net. Two spellings get such a name through.
Which one a script takes depends on what it does with the string, so there is one
function per case. All of them pass a name without a leading dash unchanged.

====================================  ==============================  =================
script and option                     what it does with a name        function
====================================  ==============================  =================
``route.py`` / ``route_diff.py``      strips it, then its own name    :func:`names`
``--nets``                            first and fnmatch second
``route_planes.py --nets``            strips it, exact name           :func:`names`
``qfp_dogbone_fanout.py`` ``--nets``  strips it, exact name           :func:`names`
/ ``--exclude-nets`` (ours)
``--power-nets``,                     a pattern, not stripped         :func:`patterns`
``--length-match-group``,
``--polarity-swap-nets``
``repair_planes.py --nets``,          exact name, not stripped        :func:`exact_flag`
``route_planes.py --gnd-via-net``,
``prune_orphan_stubs.py --net``
====================================  ==============================  =================

:func:`names` is preferred over a pattern where both work: a name KRT reads as a
name still means that one net, also when it holds ``[`` or ends another net's path.
"""
from __future__ import annotations

from collections.abc import Iterable


def names(nets: Iterable[str]) -> list[str]:
    """For a script that strips each name: ``-SOLAR`` as ``" -SOLAR"``."""
    return [f" {n}" if n.startswith("-") else n for n in nets]


def patterns(globs: Iterable[str]) -> list[str]:
    """For an option matched as a pattern: ``-SOLAR`` as ``[-]SOLAR``."""
    return [f"[-]{g[1:]}" if g.startswith("-") else g for g in globs]


def exact_flag(flag: str, nets: list[str]) -> list[str]:
    """``flag`` and its nets, for a script that compares the string as it is.
    ``--nets=-SOLAR`` is the only spelling left there, and argparse reads one value
    from it, so a dashed name among several raises ``ValueError``."""
    dashed = [n for n in nets if n.startswith("-")]
    if not dashed:
        return [flag, *nets]
    if len(nets) > 1:
        msg = (f"KRT cannot be given {dashed[0]!r} together with other nets here: a name "
               f"that starts with '-' has to be the only one in the call")
        raise ValueError(msg)
    return [f"{flag}={nets[0]}"]
