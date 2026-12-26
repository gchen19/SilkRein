"""The ``silkrein`` command: every MCP tool as one shell command (#875).

``main`` decides between the MCP server (no argument, or ``serve``) and a command.
Nothing here writes a tool a second time: :mod:`.catalogue` reads the tool modules'
source, :mod:`.arguments` turns flags into the arguments the tool's own schema
declares, the registered tool runs with its path guard, its refusals and its records,
and :mod:`.verdict` says in one line what came out.

This package's imports stay light, so ``--help``, ``--version`` and ``tools`` answer
at once and a tool call loads that tool's module only. How to use it:
``docs/command_line.md``.
"""
from silkrein.server.command.entry import main

__all__ = ["main"]
