"""MCP server (stdio) that registers the Packet Tracer tool set and forwards
calls through ``PTBridge`` to the PT extension."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from typing import Any

import mcp.types as mcp_types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from .bridge import PTBridge, use_window
from .files import call_file_tool
from .ios import configure_ios_device
from .lifecycle import orphan_watchdog
from .pc import run_pc_command
from .programs import run_device_code
from .slots import call_add_module
from .tools import TOOLS, TOOLS_BY_NAME
from .trace import explain_ping
from .windows import list_windows
from .wireless import connect_wireless

log = logging.getLogger(__name__)

WINDOW_ARG = {
    "type": "integer",
    "description": "Which Packet Tracer, from listWindows. Only needed when several are open.",
}


class MCPRequestError(ValueError):
    """Raised when an MCP client sends malformed tool arguments."""


def _to_text_content(payload: Any) -> list[mcp_types.TextContent]:
    """Wrap a JSON-serializable payload as a single TextContent block."""
    if isinstance(payload, str):
        text = payload
    else:
        try:
            text = json.dumps(payload, indent=2, default=str)
        except (TypeError, ValueError):
            text = str(payload)
    return [mcp_types.TextContent(type="text", text=text)]


def _image_result(result: Any) -> list[mcp_types.TextContent | mcp_types.ImageContent]:
    """Turn a getWorkspaceImage result into an image block plus its metadata.

    The base64 is moved into the ImageContent block so it is not repeated
    as text. Anything without image data falls back to plain text.
    """
    if not isinstance(result, dict):
        return _to_text_content(result)
    data = result.get("data")
    mime = result.get("mimeType")
    if (
        result.get("success") is False
        or not isinstance(data, str)
        or not isinstance(mime, str)
    ):
        return _to_text_content(result)
    meta = {k: v for k, v in result.items() if k != "data"}
    return [
        mcp_types.ImageContent(type="image", data=data, mimeType=mime),
        *_to_text_content(meta),
    ]


def _explain_old_extension(result: Any) -> Any:
    if not isinstance(result, dict) or result.get("success") is not False:
        return result
    error = str(result.get("error", ""))
    if "unsupported tool" not in error:
        return result
    hint = (
        "The Packet Tracer extension is older than this server. Install the "
        "latest cisco-pt-mcp.pts and restart Packet Tracer."
    )
    return {**result, "error": f"{error}. {hint}"}


def _normalize_tool_arguments(arguments: Any) -> dict[str, Any]:
    """Ensure MCP tool arguments arrive as a JSON object."""
    if arguments is None:
        return {}
    if not isinstance(arguments, dict):
        raise MCPRequestError("tool arguments must be a JSON object")
    return arguments


def _with_window(schema: dict[str, Any]) -> dict[str, Any]:
    return {**schema, "properties": {**schema["properties"], "window": WINDOW_ARG}}


def tool_descriptors() -> list[mcp_types.Tool]:
    return [
        mcp_types.Tool(
            name=t["name"],
            description=t["description"],
            inputSchema=t["inputSchema"]
            if t["name"] == "listWindows"
            else _with_window(t["inputSchema"]),
        )
        for t in TOOLS
    ]


def build_server(bridge: PTBridge) -> Server:
    """Wire MCP handlers onto a fresh ``Server`` instance."""
    app: Server = Server("cisco-pt-mcp")
    descriptors = tool_descriptors()

    @app.list_tools()
    async def list_tools() -> list[mcp_types.Tool]:
        return descriptors

    @app.call_tool()
    async def call_tool(
        name: str, arguments: dict[str, Any]
    ) -> list[mcp_types.TextContent | mcp_types.ImageContent]:
        if name not in TOOLS_BY_NAME:
            return _to_text_content(
                {"success": False, "error": f"unknown tool: {name}"}
            )

        # First call also covers the "PT not yet running" warmup window.
        if not bridge.is_connected:
            try:
                await bridge.wait_until_connected(timeout=30.0)
            except RuntimeError as exc:
                return _to_text_content({"success": False, "error": str(exc)})

        try:
            args = dict(_normalize_tool_arguments(arguments))
            window = args.pop("window", None)
            with use_window(None if window is None else int(window)):
                if name == "addModule":
                    result = await call_add_module(bridge, args)
                elif name == "configureIosDevice":
                    result = await configure_ios_device(
                        bridge,
                        device_name=str(args.get("deviceName", "")),
                        commands=args.get("commands", ""),
                        save=args.get("save", True) is not False,
                        command_timeout_ms=args.get("commandTimeoutMs"),
                    )
                elif name == "runPcCommand":
                    result = await run_pc_command(
                        bridge,
                        device_name=str(args.get("deviceName", "")),
                        command=str(args.get("command", "")),
                        timeout_ms=args.get("timeoutMs") or 15000,
                    )
                elif name == "connectWireless":
                    result = await connect_wireless(
                        bridge, str(args.get("deviceName", ""))
                    )
                elif name == "explainPing":
                    result = await explain_ping(
                        bridge,
                        str(args.get("sourceDevice", "")),
                        str(args.get("destinationDevice", "")),
                    )
                elif name == "runDeviceCode":
                    result = await run_device_code(
                        bridge,
                        str(args.get("deviceName", "")),
                        str(args.get("code", "")),
                    )
                elif name == "listWindows":
                    result = await list_windows(bridge)
                elif name in ("saveNetwork", "openNetwork"):
                    result = await call_file_tool(bridge, name, args)
                elif name == "getWorkspaceImage":
                    return _image_result(await bridge.call_tool(name, args))
                else:
                    result = await bridge.call_tool(name, args)
        except MCPRequestError as exc:
            log.warning("tool %s rejected invalid arguments: %s", name, exc)
            return _to_text_content({"success": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            log.exception("tool %s failed", name)
            return _to_text_content({"success": False, "error": str(exc)})

        return _to_text_content(_explain_old_extension(result))

    return app


async def run() -> None:
    """Run bridge + MCP stdio server until cancelled."""
    bridge = PTBridge()
    await bridge.start()
    # uv-spawned instances can be orphaned when the wrapper is killed but
    # our stdin pipe stays open — exit with our ancestors then.
    watchdog = asyncio.create_task(orphan_watchdog())
    try:
        app = build_server(bridge)
        async with stdio_server() as (read_stream, write_stream):
            await app.run(
                read_stream,
                write_stream,
                app.create_initialization_options(),
            )
    finally:
        watchdog.cancel()
        await bridge.stop()


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="cisco-pt-mcp",
        description="cisco-pt-mcp: MCP server that drives Cisco Packet Tracer through the bridge extension.",
    )
    parser.add_argument(
        "--log-level",
        default=os.environ.get("CISCO_PT_MCP_LOG_LEVEL", "INFO"),
    )
    args = parser.parse_args()

    # Logging goes to stderr; stdout is reserved for stdio MCP framing.
    logging.basicConfig(
        level=args.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
