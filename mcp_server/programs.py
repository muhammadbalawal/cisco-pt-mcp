from __future__ import annotations

import asyncio
import re
import socket
from typing import Any

SETTLE_S = 1.0
POPUP_TIMEOUT_S = 180.0

REAL_NETWORK = re.compile(r"\bReal(HTTP|WS|TCP|UDP)\w*")
SERVER_START = re.compile(r"\bstart\(\s*(\d+)\s*\)")


def _network_address() -> str | None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("10.255.255.255", 1))
            return probe.getsockname()[0]
        except OSError:
            return None


def _server_urls(code: str) -> list[str]:
    port = SERVER_START.search(code)
    if "RealHTTPServer" not in code or not port:
        return []
    hosts = ["localhost", _network_address()]
    return [f"http://{host}:{port.group(1)}/" for host in hosts if host]


async def run_device_code(
    bridge, device_name: str, code: str, *, settle: float = SETTLE_S
) -> dict[str, Any]:
    async def program(request: dict, timeout: float | None = None) -> dict:
        return await bridge.call_tool(
            "deviceProgram",
            {"deviceName": device_name, "request": request},
            timeout=timeout,
        )

    ready = await program({"op": "prepare"})
    if not ready.get("success"):
        return ready
    if ready.get("started"):
        await asyncio.sleep(settle)

    real_network = bool(REAL_NETWORK.search(code))
    try:
        run = await program(
            {"op": "run", "project": ready["project"], "code": code},
            timeout=POPUP_TIMEOUT_S if real_network else None,
        )
    except RuntimeError as exc:
        if not real_network:
            raise
        return {
            "success": False,
            "error": (
                f"{exc}. Packet Tracer shows a popup that asks to allow this "
                "device on the real network. Ask the user to click Yes there, "
                "then run the code again."
            ),
        }
    if not run.get("success"):
        return run

    await asyncio.sleep(settle)
    read = await program({"op": "read", "since": run["since"]})
    if not read.get("success"):
        return read
    output = str(read.get("output", "")).strip()
    result = {
        "success": True,
        "language": ready["language"],
        "output": output,
    }
    if f"{ready['project']} error:" in output:
        return {**result, "success": False, "error": output}
    urls = _server_urls(code)
    return {**result, "urls": urls} if urls else result
