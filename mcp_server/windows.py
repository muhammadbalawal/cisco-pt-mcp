from __future__ import annotations

import asyncio
from typing import Any

from .bridge import use_window

ANSWER_TIMEOUT_S = 10.0


async def _describe(bridge, window: int, timeout: float) -> dict[str, Any] | None:
    with use_window(window):
        try:
            network = await bridge.call_tool("getNetwork", {}, timeout=timeout)
        except RuntimeError:
            return None
    result = network.get("result") or {}
    return {
        "window": window,
        "deviceCount": result.get("deviceCount"),
        "devices": [device["name"] for device in result.get("devices") or []],
    }


async def list_windows(bridge, *, timeout: float = ANSWER_TIMEOUT_S) -> dict[str, Any]:
    numbers = bridge.windows
    found = await asyncio.gather(*(_describe(bridge, n, timeout) for n in numbers))
    for number, window in zip(numbers, found, strict=True):
        if window is None:
            await bridge.drop_window(number)
    return {"success": True, "windows": [window for window in found if window]}
