"""#162 — a constraint-driven floorplan for a whole board.

    board file ──> Problem ──> intents (what the netlist asks for: decoupling loops, crystal,
                               switch node, pairs, rails) + the user's Brief (size, fixed parts,
                               edges, regions, distances)
                 ──> solve()   one explicit cost, a fixed seed and a fixed number of moves
                 ──> report    every cost term and every constraint, met or not

The result is a function of the inputs alone: no clock, no unordered iteration. The cost is
a construction rule, not a verdict. A board is judged by its DRC and by the router.
"""

from .brief import Brief, BriefError
from .problem import Problem, problem_from_board
from .solve import Solution, solve

__all__ = ["Brief", "BriefError", "Problem", "Solution", "problem_from_board", "solve"]
