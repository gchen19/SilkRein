# kicad_mcp: the legacy folder

SilkRein's code is not here. It lives in eleven packages under
[`packages/`](../packages/README.md), and the MCP server is `silkrein.server`. To install
and run it, follow the [main README](../README.md#installation).

This folder is being retired, starting in release 0.2.0
([#638](https://github.com/gchen19/SilkRein/issues/638)). Until then it holds:

| Path | What it is |
|---|---|
| `kicad_mcp/` | An alias for every module's old import path, so `import kicad_mcp.…` still works in a checkout. One real module, `ci_solver_job.py`, is run by file path |
| `tests/`, `scripts/`, `examples/`, `docs/` | The live test suite, tools, examples and guides. They will move, not go away |
| `pyproject.toml` | The `dev` extra and the pytest, ruff and mypy settings, plus the old `kicad-mcp` command |

Do not add product code here, and import `silkrein.…` rather than `kicad_mcp.…` in anything
new.

To work on the code, `pip install -e "./kicad_mcp[dev]"` from the repo root still gives a
working test environment, and it is what CI uses. The `kicad-mcp` package on PyPI is a
different project.
