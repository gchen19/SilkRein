"""Launcher written by evals/run_scenario.py — pins the MCP server to
the checkout under test (see _server_launcher for why -m is unsafe)."""
import runpy
import sys

sys.path.insert(0, '/home/user/SilkRoute/kicad_mcp')
runpy.run_module("kicad_mcp.server", run_name="__main__")
