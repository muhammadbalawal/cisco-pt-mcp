"""Call one extension function through the bridge and print the result.

Not part of the pytest suite. Like e2e_live.py it binds the bridge port, so
no MCP client may be running cisco-pt-mcp at the same time.

Usage:
    python tests/pt_call.py <tool> ['<json args object>'] [--save NAME]

Examples:
    python tests/pt_call.py getNetwork
    python tests/pt_call.py devReload
    python tests/pt_call.py devCall '{"name": "getWorkspaceImage", "args": ["PNG"]}'

If the result carries an image (``data`` + ``mimeType``), the image is written
to tests/.live/<NAME or tool>.<ext> and the base64 is left out of the output.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
from pathlib import Path

from mcp_server.bridge import PTBridge

LIVE_DIR = Path(__file__).resolve().parent / ".live"
EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg"}


def save_image(result: dict, name: str) -> Path | None:
    """Write an image result to tests/.live and strip its base64 in place."""
    data = result.get("data")
    mime = result.get("mimeType")
    if not isinstance(data, str) or mime not in EXTENSIONS:
        return None
    LIVE_DIR.mkdir(exist_ok=True)
    path = LIVE_DIR / f"{name}.{EXTENSIONS[mime]}"
    path.write_bytes(base64.b64decode(data))
    result["data"] = f"<{len(data)} base64 chars saved to {path}>"
    return path


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("tool")
    parser.add_argument("args", nargs="?", default="{}")
    parser.add_argument("--save", help="file name (no extension) for an image result")
    opts = parser.parse_args()

    tool_input = json.loads(opts.args)
    if not isinstance(tool_input, dict):
        parser.error("args must be a JSON object")

    bridge = PTBridge()
    await bridge.start()
    try:
        await bridge.wait_until_connected(timeout=60)
        result = await bridge.call_tool(opts.tool, tool_input)
    finally:
        await bridge.stop()

    save_image(result, opts.save or opts.tool)
    print(json.dumps(result, indent=2, default=str))
    return 0 if result.get("success", True) is not False else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
