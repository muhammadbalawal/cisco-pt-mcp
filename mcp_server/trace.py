from __future__ import annotations

import asyncio
import time
from typing import Any

PING_TIMEOUT_S = 20.0
POLL_INTERVAL_S = 0.3
STEPS_PER_POLL = 5
ATTEMPTS = 3
RESEND_PAUSE_S = 1.0

STOPPED = {"dropped", "not_forwarded", "unexpected", "collision"}


def _reached(hops: list[dict], source: str) -> bool:
    return any(
        hop["protocol"] == "ICMP"
        and hop["status"] == "accepted"
        and hop["device"] == source
        for hop in hops
    )


def _stopped_hop(hops: list[dict]) -> dict | None:
    pings = [hop for hop in hops if hop["protocol"] == "ICMP"]
    return next((hop for hop in pings if hop["status"] in STOPPED), None)


def _lost_to_arp(result: dict) -> bool:
    return not result.get("timedOut") and any(
        "ARP" in reason for reason in result["why"][-1:]
    )


async def _trace(
    session, source: str, timeout: float, poll_interval: float
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        state = await session({"op": "step", "steps": STEPS_PER_POLL})
        if not state.get("success"):
            return state
        hops = state.get("hops") or []
        if _reached(hops, source):
            return {"success": True, "reachable": True, "hops": hops}
        stopped = _stopped_hop(hops)
        timed_out = time.monotonic() >= deadline
        if stopped or timed_out:
            pings = [hop for hop in hops if hop["protocol"] == "ICMP"]
            last = stopped or (pings[-1] if pings else None)
            return {
                "success": True,
                "reachable": False,
                "stoppedAt": last["device"] if last else source,
                "why": last["reasons"] if last else ["The ping never left."],
                "timedOut": timed_out and not stopped,
                "hops": hops,
            }
        await asyncio.sleep(poll_interval)


async def explain_ping(
    bridge,
    source: str,
    destination: str,
    *,
    timeout: float = PING_TIMEOUT_S,
    poll_interval: float = POLL_INTERVAL_S,
    resend_pause: float = RESEND_PAUSE_S,
) -> dict[str, Any]:
    async def session(request: dict) -> dict:
        return await bridge.call_tool("tracePing", {"request": request})

    started = await session(
        {"op": "start", "source": source, "destination": destination}
    )
    if not started.get("success"):
        return started
    result: dict[str, Any] = {}
    try:
        for attempt in range(ATTEMPTS):
            if attempt:
                await session({"op": "pause"})
                await asyncio.sleep(resend_pause)
                await session({"op": "resend"})
            result = await _trace(session, source, timeout, poll_interval)
            if not result.get("success") or result.get("reachable"):
                break
            if not _lost_to_arp(result):
                break
    finally:
        await session(
            {"op": "finish", "wasSimulation": bool(started.get("wasSimulation"))}
        )
    return result
