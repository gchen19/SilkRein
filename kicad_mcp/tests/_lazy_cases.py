"""A module fixture that builds one case per name, each on first use (#306).

A fixture that builds a whole corpus up front suits one worker. The hosted suite
deals single tests over about 80 workers, so each worker that got one test of the
module built every case: 25 builds of the scorecard corpus in one run.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import TypeVar

T = TypeVar("T")


class LazyCases(Mapping[str, T]):
    """``{name: make(name)}``: a case is built when it is read, then kept.

    ``name in cases`` and ``len(cases)`` build nothing. A ``make`` that raises
    fails the test that asked, and again for the next one: nothing is kept.
    """

    def __init__(self, names: Iterable[str], make: Callable[[str], T]) -> None:
        self._names = tuple(dict.fromkeys(names))
        self._make = make
        self._built: dict[str, T] = {}

    def __getitem__(self, name: str) -> T:
        if name not in self._built:
            if name not in self._names:
                raise KeyError(name)
            self._built[name] = self._make(name)
        return self._built[name]

    def __contains__(self, name: object) -> bool:
        return name in self._names

    def __iter__(self) -> Iterator[str]:
        return iter(self._names)

    def __len__(self) -> int:
        return len(self._names)
