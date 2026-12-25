"""The MCP server with the command's short results: verdict line, short JSON, path of the full one.

Only the reply to a call differs from `silkrein serve`. The output schemas are left out of the
tool list, because a short result does not fit them."""
import json

import kicad_mcp  # noqa: F401 - in a checkout this puts the packages on the path
from silkrein.server.command import entry, verdict
from silkrein.server.mcp_app import StructuredToolError
from silkrein.server.server import main, mcp


def text_of(name, result):
    """What `silkrein NAME ...` prints for this result."""
    word, why, code = verdict.judge(name, result)
    if isinstance(result, str):
        return f"{word}\n{result}"
    lines = [f"{word}: {why}" if why else word]
    short = verdict.short(name, result, lambda v: len(json.dumps(v, ensure_ascii=False, default=str)))
    if code == verdict.REFUSED and isinstance(short, dict):
        said = ("ok", "error_type", "reason", "did_you_mean")
        short = {k: v for k, v in short.items() if k not in said}
    if short:
        lines.append(json.dumps(short, ensure_ascii=False, default=str, separators=(",", ":")))
        if short != result and code != verdict.REFUSED:
            lines.append(f"full result: {entry._full_file(name, result)}")
    return "\n".join(lines)


async def call(name, arguments):
    from mcp.types import TextContent
    manager = mcp._tool_manager
    try:
        result = await manager.call_tool(name, arguments, context=mcp.get_context(),
                                         convert_result=False)
    except Exception as exc:
        cause = exc.__cause__
        if not isinstance(cause, StructuredToolError):
            raise
        result = cause.result
    return [TextContent(type="text", text=text_of(name, result))]


async def tools():
    return [t.model_copy(update={"outputSchema": None}) for t in await mcp.list_tools()]


mcp._mcp_server.list_tools()(tools)
mcp._mcp_server.call_tool(validate_input=False)(call)
if __name__ == "__main__":
    main()
