from __future__ import annotations

import asyncio
import time
from typing import Any

JOIN_TIMEOUT_S = 20.0
POLL_INTERVAL_S = 0.5

DEFAULT_SSID = "Default"


def _why_not_joined(device_name: str, access_points: list[dict]) -> str:
    if not access_points:
        return (
            "There is no access point or Wi-Fi router in the workspace. Add an "
            "AccessPoint-PT or Linksys-WRT300N, then call connectWireless again."
        )
    joinable = [
        ap for ap in access_points if ap.get("open") and ap.get("ssid") == DEFAULT_SSID
    ]
    if joinable:
        names = ", ".join(str(ap.get("name")) for ap in joinable)
        return (
            f"{device_name} did not join {names} in time. Check that it is "
            "powered on and close by, then call connectWireless again."
        )
    found = ", ".join(f"{ap.get('name')} ({ap.get('ssid')})" for ap in access_points)
    return (
        f"{device_name} can only join an open network named {DEFAULT_SSID}. "
        f"Found: {found}. For another name or a password, set it by hand on "
        f"{device_name} in Packet Tracer (Desktop, PC Wireless)."
    )


async def connect_wireless(
    bridge,
    device_name: str,
    *,
    timeout: float = JOIN_TIMEOUT_S,
    poll_interval: float = POLL_INTERVAL_S,
) -> dict[str, Any]:
    started = await bridge.call_tool("startWireless", {"deviceName": device_name})
    if not started.get("success"):
        return started

    deadline = time.monotonic() + timeout
    while True:
        state = await bridge.call_tool("readWireless", {"deviceName": device_name})
        if not state.get("success"):
            return state
        state["cardInstalled"] = bool(started.get("cardInstalled"))
        if state.get("associated"):
            return state
        access_points = state.get("accessPoints") or []
        if not access_points or time.monotonic() >= deadline:
            state["success"] = False
            state["error"] = _why_not_joined(device_name, access_points)
            return state
        await asyncio.sleep(poll_interval)
